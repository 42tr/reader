//! One independently published Git snapshot per book.
use super::*;
use regex::Regex;
use rusqlite::OptionalExtension;
use serde::Serialize;
use std::{
    io::Write,
    os::unix::process::CommandExt,
    process::{Command, Stdio},
    time::Instant,
};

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

type Busy = Arc<Mutex<std::collections::HashSet<String>>>;
struct Guard(Busy, String);
impl Drop for Guard {
    fn drop(&mut self) {
        self.0.lock().unwrap().remove(&self.1);
    }
}
pub struct Source {
    dir: PathBuf,
    busy: Busy,
    slots: Arc<tokio::sync::Semaphore>,
}
impl Source {
    pub fn new(data: &Path, db: &Connection) -> rusqlite::Result<Self> {
        let tx = db.unchecked_transaction()?;
        tx.execute_batch("CREATE TABLE IF NOT EXISTS git_books(
          id TEXT PRIMARY KEY NOT NULL, config TEXT NOT NULL, active TEXT,
          generation TEXT, book TEXT, revision TEXT, success INTEGER, checked INTEGER, error TEXT);")?;
        if tx.table_exists(None, "git_source")? {
            let prior:Option<(String,Option<String>)>=tx.query_row(
             "SELECT json_extract(config,'$.title'),id FROM git_source WHERE config IS NOT NULL",
             [],|r|Ok((r.get(0)?,r.get(1)?))).optional()?;
            if let Some((title, old)) = prior {
                let id = digest(title);
                // A failed legacy rename can leave the prior book active under another ID.
                if let Some(old) = old.filter(|v| v != &id) {
                    tx.execute("INSERT INTO git_books SELECT id,active,active,generation,book,revision,success,success,NULL FROM git_source",[])?;
                    tx.execute("INSERT INTO git_books(id,config,error,checked) SELECT ?,config,error,checked FROM git_source WHERE id=?",
                        params![id,old])?;
                } else {
                    tx.execute("INSERT INTO git_books SELECT ?,config,active,generation,book,revision,success,checked,error FROM git_source",[id])?;
                }
            }
            tx.execute_batch("ALTER TABLE git_source RENAME TO git_source_legacy;")?;
        }
        tx.commit()?;
        let service = Self {
            dir: data.join("git-snapshots"),
            busy: Busy::default(),
            slots: Arc::new(tokio::sync::Semaphore::new(2)),
        };
        // Only sweep orphaned directories before any worker has started.
        if service.dir.canonicalize().ok().as_ref() == Some(&service.dir) {
            let mut q =
                db.prepare("SELECT generation FROM git_books WHERE generation IS NOT NULL")?;
            let live = q
                .query_map([], |r| r.get::<_, String>(0))?
                .collect::<rusqlite::Result<std::collections::HashSet<_>>>()?;
            if let Ok(entries) = fs::read_dir(&service.dir) {
                for e in entries.flatten() {
                    let n = e.file_name().to_string_lossy().into_owned();
                    if generation(n.strip_prefix("stage-").unwrap_or(&n)) && !live.contains(&n) {
                        let _ = fs::remove_dir_all(e.path());
                    }
                }
            }
        }
        Ok(service)
    }
    fn lock(&self, id: &str) -> Result<Guard> {
        if !self.busy.lock().unwrap().insert(id.to_owned()) {
            return Err(Code::CONFLICT);
        }
        Ok(Guard(self.busy.clone(), id.to_owned()))
    }
    fn remove(&self, name: &str) {
        if generation(name) && self.dir.canonicalize().ok().as_ref() == Some(&self.dir) {
            let _ = fs::remove_dir_all(self.dir.join(name));
        }
    }
    fn directory(&self) -> Result<()> {
        if !self.dir.exists() {
            fs::create_dir_all(&self.dir).map_err(|_| ERR)?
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
fn secrets() -> Vec<Secret> {
    let read = || -> Option<Vec<Secret>> {
        let path = env::var_os("READER_GIT_SECRET")?;
        let m = fs::symlink_metadata(&path).ok()?;
        if !m.is_file() || m.mode() & 0o077 != 0 || m.len() > 262144 {
            return None;
        }
        let raw = fs::read(path).ok()?;
        let list: Vec<Secret> = serde_json::from_slice(&raw)
            .or_else(|_| serde_json::from_slice(&raw).map(|s| vec![s]))
            .ok()?;
        let url=Regex::new(r"^(https://[a-zA-Z0-9.-]+|http://127\.0\.0\.1)(:[0-9]{1,5})?(/[a-zA-Z0-9_-][a-zA-Z0-9_.-]*){2}\.git$").unwrap();
        let mut seen = std::collections::HashSet::new();
        list.iter()
            .all(|s| {
                url.is_match(&s.repo)
                    && !s.user.is_empty()
                    && !s.token.is_empty()
                    && seen.insert(s.repo.clone())
            })
            .then_some(list)
    };
    read().unwrap_or_default()
}
pub async fn status(State(a): State<App>) -> Result<Json<Value>> {
    let repos: Vec<_> = secrets().into_iter().map(|s| s.repo).collect();
    let db = a.db.lock().unwrap();
    let busy = a.source.busy.lock().unwrap();
    let mut q = db
        .prepare(
            "SELECT id,config,active,revision,success,checked,error FROM git_books ORDER BY rowid",
        )
        .map_err(|_| ERR)?;
    let rows=q.query_map([],|r|{
        let text=|i|r.get::<_,Option<String>>(i);
        let cfg=|i|text(i).map(|v|v.and_then(|s|serde_json::from_str::<Config>(&s).ok()));
        let id=r.get::<_,String>(0)?;
        Ok(json!({"id":id,"busy":busy.contains(&id),"config":cfg(1)?,"active":cfg(2)?,
        "revision":text(3)?,"success":r.get::<_,Option<i64>>(4)?,"checked":r.get::<_,Option<i64>>(5)?,"error":text(6)?}))
    }).map_err(|_|ERR)?.collect::<rusqlite::Result<Vec<_>>>().map_err(|_|ERR)?;
    Ok(Json(json!({"repos":repos,"books":rows})))
}
pub async fn create(State(a): State<App>, Json(cfg): Json<Config>) -> Result<Code> {
    save(a, None, cfg)
}
pub async fn edit(
    State(a): State<App>,
    Param(id): Param<String>,
    Json(cfg): Json<Config>,
) -> Result<Code> {
    save(a, Some(id), cfg)
}
fn save(a: App, target: Option<String>, cfg: Config) -> Result<Code> {
    let choices = secrets();
    if choices.is_empty() {
        return Err(Code::FORBIDDEN);
    }
    cfg.validate(&choices.iter().find(|s| s.repo == cfg.repo).ok_or(BAD)?.repo)?;
    let id = digest(&cfg.title);
    if target.as_ref().is_some_and(|t| t != &id) {
        return Err(BAD);
    }
    let guard = a.source.lock(&id)?;
    let sql = if target.is_some() {
        "UPDATE git_books SET config=?,checked=NULL,error=NULL WHERE id=?"
    } else {
        "INSERT OR IGNORE INTO git_books(config,id) VALUES(?,?)"
    };
    if a.db
        .lock()
        .unwrap()
        .execute(sql, params![json!(cfg).to_string(), id])
        .map_err(|_| ERR)?
        == 0
    {
        return Err(if target.is_some() {
            MISS
        } else {
            Code::CONFLICT
        });
    }
    start(a, guard);
    Ok(Code::ACCEPTED)
}
pub async fn sync(
    State(a): State<App>,
    Param(id): Param<String>,
    Json(_): Json<Value>,
) -> Result<Code> {
    let guard = a.source.lock(&id)?;
    config(&a, &id)?;
    start(a, guard);
    Ok(Code::ACCEPTED)
}
pub async fn disable(State(a): State<App>, Param(id): Param<String>) -> Result<Code> {
    let _guard = a.source.lock(&id)?;
    let old: Option<String> =
        a.db.lock()
            .unwrap()
            .query_row(
                "DELETE FROM git_books WHERE id=? RETURNING generation",
                [&id],
                |r| r.get(0),
            )
            .optional()
            .map_err(|_| ERR)?
            .ok_or(MISS)?;
    a.version.fetch_add(1, Ordering::Release);
    if let Some(name) = old {
        tokio::task::spawn_blocking(move || a.source.remove(&name));
    }
    Ok(Code::NO_CONTENT)
}
fn config(a: &Service, id: &str) -> Result<String> {
    a.db.lock()
        .unwrap()
        .query_row("SELECT config FROM git_books WHERE id=?", [id], |r| {
            r.get(0)
        })
        .optional()
        .map_err(|_| ERR)?
        .ok_or(MISS)
}
fn due(a: &Service) -> rusqlite::Result<Vec<String>> {
    let db = a.db.lock().unwrap();
    let mut q=db.prepare("SELECT id FROM git_books WHERE checked IS NULL OR unixepoch()-checked>=60*json_extract(config,'$.minutes') ORDER BY checked")?;
    q.query_map([], |r| r.get(0))?.collect()
}
pub async fn watch(a: App) {
    loop {
        for id in due(&a).unwrap_or_default() {
            if let Ok(guard) = a.source.lock(&id) {
                start(a.clone(), guard);
            }
        }
        tokio::time::sleep(Duration::from_secs(5)).await;
    }
}
fn start(a: App, guard: Guard) {
    tokio::spawn(async move {
        let permit = a.source.slots.clone().acquire_owned().await.unwrap();
        tokio::task::spawn_blocking(move || {
            let _permit = permit;
            let id = &guard.1;
            let name = format!("{:032x}", rand::random::<u128>());
            if let Err(code) = update(&a, id, &name) {
                let message = match code {
                    Code::FORBIDDEN => "请检查这本书的仓库授权",
                    Code::BAD_GATEWAY => "拉取失败，请检查仓库权限、分支、目录和文件格式",
                    Code::GATEWAY_TIMEOUT => "同步超时，请检查仓库网络",
                    _ => "导入失败，请检查快照目录和磁盘空间",
                };
                let _ = a.db.lock().unwrap().execute(
                    "UPDATE git_books SET error=?,checked=unixepoch() WHERE id=?",
                    params![message, id],
                );
                a.source.remove(&name);
            }
            if a.source.dir.canonicalize().ok().as_ref() == Some(&a.source.dir) {
                let _ = fs::remove_dir_all(a.source.dir.join(format!("stage-{name}")));
            }
            drop(guard);
        });
    });
}
fn update(a: &Service, id: &str, name: &str) -> Result<()> {
    let raw = config(a, id)?;
    let cfg: Config = serde_json::from_str(&raw).map_err(|_| ERR)?;
    let secret = secrets()
        .into_iter()
        .find(|s| s.repo == cfg.repo)
        .ok_or(Code::FORBIDDEN)?;
    cfg.validate(&secret.repo).map_err(|_| Code::FORBIDDEN)?;
    a.source.directory()?;
    let (mut previous, current): (Option<String>, Option<String>) =
        a.db.lock()
            .unwrap()
            .query_row(
                "SELECT CASE WHEN active=config THEN revision END, generation FROM git_books WHERE id=?",
                [id],
                |r| Ok((r.get(0)?, r.get(1)?)),
            )
            .map_err(|_| ERR)?;
    let prior = current
        .clone()
        .filter(|v| generation(v))
        .map(|v| a.source.dir.join(v))
        .filter(|p| p.is_dir() && p.canonicalize().as_ref().ok() == Some(p));
    if prior.is_none() {
        previous = None
    }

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
                "UPDATE git_books SET checked=unixepoch(),success=unixepoch(),error=NULL WHERE id=?",
                [id],
            )
            .map_err(|_| ERR)?;
        return Ok(());
    }
    let root = stage.join("books");
    let files = snapshot(&root).map_err(|_| ERR)?;
    let mut books = scan(&root, &files).map_err(|_| ERR)?;
    let mut book = books.pop().ok_or(ERR)?;
    if !books.is_empty() || book.id != id || book.folder != Path::new(&cfg.title) {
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
    fs::rename(root, a.source.dir.join(name)).map_err(|_| ERR)?;
    // One SQLite statement switches both metadata and immutable file generation.
    let db = a.db.lock().unwrap();
    db.execute(
        "UPDATE git_books SET active=config,generation=?,book=?,revision=?,
        checked=unixepoch(),success=unixepoch(),error=NULL WHERE id=?",
        params![name, data, head, id],
    )
    .map_err(|_| ERR)?;
    drop(db);
    if let Some(old) = current {
        a.source.remove(&old);
    }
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

#[cfg(test)]
mod tests {
    use super::*;
    #[test]
    fn migration_keeps_current_book_and_does_not_restore_removed_sources() {
        let db = Connection::open_in_memory().unwrap();
        db.execute_batch("CREATE TABLE git_source(config TEXT,active TEXT,generation TEXT,id TEXT,book TEXT,revision TEXT,success INTEGER,checked INTEGER,error TEXT)").unwrap();
        let cfg=json!({"title":"旧书","branch":"main","directory":".","repo":"https://example.org/user/book.git","minutes":10}).to_string();
        let id = digest("旧书");
        db.execute(
            "INSERT INTO git_source VALUES(?1,?1,'one',?2,'book','old',1,2,NULL)",
            params![cfg, id],
        )
        .unwrap();
        let root = env::temp_dir().join(format!("jy-test-{}", rand::random::<u128>()));
        Source::new(&root, &db).unwrap();
        let row: (String, String, String) = db
            .query_row("SELECT id,config,revision FROM git_books", [], |r| {
                Ok((r.get(0)?, r.get(1)?, r.get(2)?))
            })
            .unwrap();
        assert_eq!(row, (id, cfg, "old".into()));
        db.execute("DELETE FROM git_books", []).unwrap();
        Source::new(&root, &db).unwrap();
        assert_eq!(
            db.query_row("SELECT count(*) FROM git_books", [], |r| r.get::<_, i64>(0))
                .unwrap(),
            0
        );
    }
}
