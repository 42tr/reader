//! A single, operator-authorized Git overlay. Only the published row is visible
//! to readers. The local scanner owns "works" exclusively.
use super::*;
use regex::Regex;
use serde::Serialize;
use std::{
    io::Write,
    os::unix::process::CommandExt,
    process::{Command, Stdio},
    time::Instant,
};
use tokio::sync::{Mutex as Gate, OwnedMutexGuard};

#[derive(Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct Config {
    repo: String,
    branch: String,
    directory: String,
    title: String,
    minutes: u32,
}
impl Config {
    fn validate(&self, allowed: &str) -> Result<()> {
        let segment = |s: &str| {
            !s.is_empty()
                && s.len() <= 180
                && !s.starts_with(['.', '~'])
                && s.trim() == s
                && !s.contains(['/', '\\', ':'])
                && !s.chars().any(char::is_control)
        };
        if self.repo != allowed
            || !(1..=10080).contains(&self.minutes)
            || !segment(&self.title)
            || self.directory.len() > 512
            || !(self.directory == "." || self.directory.split('/').all(segment))
            || !Regex::new(r"^[a-zA-Z0-9_][a-zA-Z0-9_./-]{0,127}$")
                .unwrap()
                .is_match(&self.branch)
            || self.branch.contains("..")
            || !self.branch.split('/').all(segment)
        {
            return Err(BAD);
        }
        Ok(())
    }
}

pub struct Source {
    dir: PathBuf,
    gate: Arc<Gate<()>>,
}
impl Source {
    pub fn new(data: &Path, db: &Connection) -> rusqlite::Result<Self> {
        db.execute_batch(
            "CREATE TABLE IF NOT EXISTS git_source(
            singleton INTEGER PRIMARY KEY CHECK(singleton=1),
            config TEXT, active TEXT, generation TEXT, id TEXT, book TEXT,
            revision TEXT, success INTEGER, checked INTEGER, error TEXT);
            INSERT OR IGNORE INTO git_source(singleton) VALUES(1);",
        )?;
        Ok(Self {
            dir: data.join("git-snapshots"),
            gate: Arc::default(),
        })
    }
    fn lock(&self) -> Result<OwnedMutexGuard<()>> {
        self.gate
            .clone()
            .try_lock_owned()
            .map_err(|_| Code::CONFLICT)
    }
    fn directory(&self) -> Result<()> {
        if !self.dir.exists() {
            fs::create_dir(&self.dir).map_err(|_| ERR)?
        }
        if self.dir.canonicalize().ok().as_ref() != Some(&self.dir) {
            return Err(ERR);
        }
        Ok(())
    }
    pub fn root(&self, a: &Service, w: &Work, remote: bool) -> Result<PathBuf> {
        if !remote {
            return Ok(a.root.clone());
        }
        let name = w.generation.as_ref().ok_or(MISS)?;
        if !generation(name) {
            return Err(MISS);
        }
        let root = self.dir.join(name);
        if root.canonicalize().ok() != Some(root.clone()) {
            return Err(MISS);
        }
        Ok(root)
    }
    fn clean(&self, keep: Option<&str>) {
        if self.dir.canonicalize().ok().as_ref() != Some(&self.dir) {
            return;
        }
        let Ok(entries) = fs::read_dir(&self.dir) else {
            return;
        };
        for entry in entries.flatten() {
            let name = entry.file_name();
            let Some(s) = name.to_str() else { continue };
            if generation(s.strip_prefix("stage-").unwrap_or(s)) && Some(s) != keep {
                let _ = fs::remove_dir_all(entry.path());
            }
        }
    }
}

fn generation(s: &str) -> bool {
    s.len() == 32 && s.bytes().all(|b| b.is_ascii_hexdigit())
}

#[derive(Deserialize, Serialize)]
struct Secret {
    repo: String,
    user: String,
    token: String,
}
fn secret() -> Option<Secret> {
    let path = env::var_os("READER_GIT_SECRET")?;
    let m = fs::symlink_metadata(&path).ok()?;
    if !m.is_file() || m.mode() & 0o077 != 0 || m.len() > 16384 {
        return None;
    }
    let s: Secret = serde_json::from_slice(&fs::read(path).ok()?).ok()?;
    let url=Regex::new(r"^(https://[a-zA-Z0-9.-]+|http://127\.0\.0\.1)(:[0-9]{1,5})?(/[a-zA-Z0-9_-][a-zA-Z0-9_.-]*){2}\.git$").unwrap();
    (url.is_match(&s.repo) && !s.user.is_empty() && !s.token.is_empty()).then_some(s)
}

pub async fn status(State(a): State<App>) -> Result<Json<Value>> {
    let busy = a.source.lock().is_err();
    let allowed = secret().map(|s| s.repo);
    let db = a.db.lock().unwrap();
    db.query_row(
        "SELECT config,revision,success,checked,error,active FROM git_source",
        [],
        |r| {
            let value = |i| -> rusqlite::Result<Option<String>> { r.get(i) };
            let config = value(0)?;
            let active = value(5)?;
            Ok(Json(json!({"busy":busy,"allowed":allowed,
            "config":config.and_then(|s|serde_json::from_str::<Config>(&s).ok()),
            "active":active.and_then(|s|serde_json::from_str::<Config>(&s).ok()),
            "revision":value(1)?,"success":r.get::<_,Option<i64>>(2)?,
            "checked":r.get::<_,Option<i64>>(3)?,"error":value(4)?})))
        },
    )
    .map_err(|_| ERR)
}

pub async fn save(State(a): State<App>, Json(cfg): Json<Config>) -> Result<Code> {
    let guard = a.source.lock()?;
    cfg.validate(&secret().ok_or(Code::FORBIDDEN)?.repo)?;
    a.db.lock()
        .unwrap()
        .execute(
            "UPDATE git_source SET config=?,checked=NULL,error=NULL",
            [json!(cfg).to_string()],
        )
        .map_err(|_| ERR)?;
    start(a, guard);
    Ok(Code::ACCEPTED)
}
pub async fn sync(State(a): State<App>, Json(_): Json<Value>) -> Result<Code> {
    let guard = a.source.lock()?;
    config(&a)?.ok_or(BAD)?;
    start(a, guard);
    Ok(Code::ACCEPTED)
}
pub async fn disable(State(a): State<App>) -> Result<Code> {
    let guard = a.source.lock()?;
    {
        let db = a.db.lock().unwrap();
        db.execute("INSERT OR REPLACE INTO git_source(singleton) VALUES(1)", [])
            .map_err(|_| ERR)?;
        a.version.fetch_add(1, Ordering::Release);
    }
    tokio::task::spawn_blocking(move || {
        let _guard = guard;
        a.source.clean(None)
    });
    Ok(Code::NO_CONTENT)
}

fn config(a: &Service) -> Result<Option<String>> {
    a.db.lock()
        .unwrap()
        .query_row("SELECT config FROM git_source", [], |r| r.get(0))
        .map_err(|_| ERR)
}

pub async fn watch(a: App) {
    loop {
        if let Ok(guard) = a.source.lock() {
            let due=a.db.lock().unwrap().query_row(
                "SELECT config IS NOT NULL AND (checked IS NULL OR unixepoch()-checked>=60*json_extract(config,'$.minutes')) FROM git_source",
                [],|r|r.get::<_,bool>(0)).unwrap_or(false);
            if due {
                start(a.clone(), guard);
            }
        }
        tokio::time::sleep(Duration::from_secs(5)).await;
    }
}
fn start(a: App, guard: OwnedMutexGuard<()>) {
    tokio::task::spawn_blocking(move || {
        let _guard = guard;
        if let Err(code) = update(&a) {
            let message = match code {
                Code::FORBIDDEN => "请检查服务器的仓库授权文件",
                Code::BAD_GATEWAY => "拉取失败，请检查 Git、仓库权限、分支、LFS 和文件格式",
                Code::GATEWAY_TIMEOUT => "同步超时，请检查仓库网络",
                _ => "导入失败，请检查运行依赖、快照目录和磁盘空间",
            };
            let _ = a.db.lock().unwrap().execute(
                "UPDATE git_source SET error=?,checked=unixepoch()",
                [message],
            );
        }
        let current =
            a.db.lock()
                .unwrap()
                .query_row("SELECT generation FROM git_source", [], |r| {
                    r.get::<_, Option<String>>(0)
                });
        if let Ok(keep) = current {
            a.source.clean(keep.as_deref())
        }
    });
}

fn update(a: &Service) -> Result<()> {
    let raw = config(a)?.ok_or(BAD)?;
    let cfg: Config = serde_json::from_str(&raw).map_err(|_| ERR)?;
    let secret = secret().ok_or(Code::FORBIDDEN)?;
    cfg.validate(&secret.repo).map_err(|_| Code::FORBIDDEN)?;
    a.source.directory()?;
    let (mut previous, current): (Option<String>, Option<String>) =
        a.db.lock()
            .unwrap()
            .query_row(
                "SELECT CASE WHEN active=config THEN revision END, generation FROM git_source",
                [],
                |r| Ok((r.get(0)?, r.get(1)?)),
            )
            .map_err(|_| ERR)?;
    let prior = current
        .filter(|v| generation(v))
        .map(|v| a.source.dir.join(v))
        .filter(|p| p.is_dir() && p.canonicalize().as_ref().ok() == Some(p));
    if prior.is_none() {
        previous = None
    }
    let name = format!("{:032x}", rand::random::<u128>());
    let stage = a.source.dir.join(format!("stage-{name}"));
    fs::create_dir(&stage).map_err(|_| ERR)?;
    let head = pull(
        &stage,
        json!({"config":cfg,"secret":secret,"previous":previous,"prior":prior}),
    )?;
    if previous.as_ref() == Some(&head) {
        a.db.lock()
            .unwrap()
            .execute(
                "UPDATE git_source SET checked=unixepoch(),success=unixepoch(),error=NULL",
                [],
            )
            .map_err(|_| ERR)?;
        return Ok(());
    }
    let root = stage.join("books");
    let files = snapshot(&root).map_err(|_| ERR)?;
    let mut books = scan(&root, &files).map_err(|_| ERR)?;
    let mut book = books.pop().ok_or(ERR)?;
    if !books.is_empty() || book.folder != Path::new(&cfg.title) {
        return Err(ERR);
    }
    for item in &mut book.manga {
        for (page, version) in item.files.iter().zip(&mut item.image_versions) {
            *version = digest(fs::read(safe(&root, page).ok_or(ERR)?).map_err(|_| ERR)?);
        }
    }
    for file in book
        .novel
        .iter()
        .chain(&book.manga)
        .flat_map(|it| &it.files)
    {
        let path = safe(&root, file).ok_or(ERR)?;
        let mut permissions = path.metadata().map_err(|_| ERR)?.permissions();
        permissions.set_readonly(true);
        fs::set_permissions(path, permissions).map_err(|_| ERR)?;
    }
    let data = json!(book).to_string();
    fs::rename(root, a.source.dir.join(&name)).map_err(|_| ERR)?;
    // One SQLite statement switches both metadata and immutable file generation.
    let db = a.db.lock().unwrap();
    db.execute(
        "UPDATE git_source SET active=config,generation=?,id=?,book=?,revision=?,
        checked=unixepoch(),success=unixepoch(),error=NULL",
        params![name, book.id, data, head],
    )
    .map_err(|_| ERR)?;
    a.version.fetch_add(1, Ordering::Release);
    Ok(())
}

fn pull(stage: &Path, job: Value) -> Result<String> {
    let mut child =
        Command::new(env::var_os("READER_GIT_PYTHON").unwrap_or_else(|| "python3".into()))
            .args(["-I", "-c", include_str!("import_git.py")])
            .env_clear()
            .env("PATH", "/usr/bin:/bin:/usr/local/bin:/opt/homebrew/bin")
            .env("LC_ALL", "C")
            .env("PYTHONUTF8", "1")
            .current_dir(stage)
            .process_group(0)
            .stdin(Stdio::piped())
            .stdout(Stdio::piped())
            .stderr(Stdio::null())
            .spawn()
            .map_err(|_| ERR)?;
    let sent = child
        .stdin
        .take()
        .unwrap()
        .write_all(job.to_string().as_bytes());
    let start = Instant::now();
    while child.try_wait().map_err(|_| ERR)?.is_none() {
        if start.elapsed() > Duration::from_secs(600) {
            unsafe {
                libc::kill(-(child.id() as i32), libc::SIGKILL);
            }
            let _ = child.wait();
            return Err(Code::GATEWAY_TIMEOUT);
        }
        std::thread::sleep(Duration::from_millis(100));
    }
    let result = child.wait_with_output().map_err(|_| ERR)?;
    let head = String::from_utf8(result.stdout).map_err(|_| ERR)?;
    let head = head.trim();
    if sent.is_err()
        || !result.status.success()
        || head.len() != 40
        || !head.bytes().all(|b| b.is_ascii_hexdigit())
    {
        return Err(Code::BAD_GATEWAY);
    }
    Ok(head.to_owned())
}
