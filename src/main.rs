mod cast;
mod library;
mod source;
use argon2::{Argon2, PasswordHash, PasswordHasher, PasswordVerifier, password_hash::SaltString};
use axum::{
    Json, Router,
    body::Body,
    extract::{DefaultBodyLimit, Path as Param, Query, Request, State},
    http::{HeaderMap, HeaderValue, StatusCode as Code, header::*},
    middleware::{self, Next},
    response::{Html, IntoResponse, Response},
    routing::{get, post, put},
};
use library::*;
use rand::rngs::OsRng;
use rusqlite::{Connection, params};
use serde::Deserialize;
use serde_json::{Value, json};
use std::{
    env, fs,
    os::unix::fs::MetadataExt,
    path::{Component, Path, PathBuf},
    sync::{
        Arc, Mutex,
        atomic::{AtomicU64, Ordering},
    },
    time::Duration,
};
use tower_http::set_header::SetResponseHeaderLayer;

type Result<T> = std::result::Result<T, Code>;
type App = Arc<Service>;
struct Service {
    root: PathBuf,
    source: source::Source,
    db: Mutex<Connection>,
    hash: String,
    verification: tokio::sync::Semaphore,
    scanning: Mutex<Watcher>,
    version: AtomicU64,
}
const ERR: Code = Code::INTERNAL_SERVER_ERROR;
const MISS: Code = Code::NOT_FOUND;
const BAD: Code = Code::BAD_REQUEST;
const DENY: Code = Code::UNAUTHORIZED;
fn data_path(root: &Path, data: &Path) -> std::io::Result<PathBuf> {
    let fail = || std::io::Error::other("data 与书库须分离，禁止不安全路径或链接");
    if data.components().any(|c| matches!(c, Component::ParentDir)) {
        return Err(fail());
    }
    let mut base = data.to_owned();
    let mut tail = vec![];
    while !base.try_exists()? {
        if base.symlink_metadata().is_ok() {
            return Err(fail());
        }
        tail.push(base.file_name().ok_or_else(fail)?.to_owned());
        base.pop();
        if base.as_os_str().is_empty() {
            base = env::current_dir()?
        }
    }
    let mut dest = base.canonicalize()?;
    dest.extend(tail.into_iter().rev());
    if dest.starts_with(root) || root.starts_with(&dest) {
        return Err(fail());
    }
    if dest.exists() {
        for e in fs::read_dir(&dest)? {
            let e = e?;
            if e.file_name()
                .to_string_lossy()
                .to_ascii_lowercase()
                .starts_with("app.db")
            {
                let m = e.path().symlink_metadata()?;
                if !m.is_file() || m.nlink() != 1 {
                    return Err(fail());
                }
            }
        }
    }
    Ok(dest)
}
#[derive(Default)]
struct Watcher {
    applied: Option<Vec<Files>>,
    candidate: Option<Vec<Files>>,
}
enum Trigger {
    Startup,
    Manual,
    Poll,
}
fn refresh(app: &Service, trigger: Trigger) -> Result<usize> {
    let automatic = matches!(trigger, Trigger::Poll);
    let mut state = if automatic {
        let Ok(guard) = app.scanning.try_lock() else {
            return Ok(0);
        };
        guard
    } else {
        app.scanning.lock().map_err(|_| ERR)?
    };
    let previous = state.candidate.take();
    let files = snapshot(&app.root).map_err(|_| ERR)?;
    if automatic {
        if state.applied.as_ref() == Some(&files) {
            return Ok(0);
        }
        if previous.as_ref() != Some(&files) {
            state.candidate = Some(files);
            return Ok(0);
        }
    }
    // Prepare off the SQLite lock. Discard a torn scan, including mid-copy replacements.
    let entries: Vec<_> = scan(&app.root, &files)
        .map_err(|_| ERR)?
        .iter()
        .map(|w| (w.id.clone(), json!(w).to_string()))
        .collect();
    if snapshot(&app.root).map_err(|_| ERR)? != files {
        return Err(Code::CONFLICT);
    }
    let mut db = app.db.lock().unwrap();
    if entries.is_empty()
        && !matches!(trigger, Trigger::Manual)
        && db
            .query_row("SELECT EXISTS(SELECT 1 FROM works)", [], |r| {
                r.get::<_, bool>(0)
            })
            .map_err(|_| ERR)?
    {
        // An empty Docker mount is indistinguishable from a deliberately emptied library.
        state.applied = Some(files);
        return Ok(0);
    }
    let tx = db.transaction().map_err(|_| ERR)?;
    tx.execute("DELETE FROM works", []).map_err(|_| ERR)?;
    {
        let mut put = tx
            .prepare("INSERT INTO works VALUES (?,?)")
            .map_err(|_| ERR)?;
        for (id, info) in &entries {
            put.execute((id, info)).map_err(|_| ERR)?;
        }
    }
    tx.commit().map_err(|_| ERR)?;
    app.version.fetch_add(1, Ordering::Release);
    state.applied = Some(files);
    Ok(entries.len())
}
fn revision(a: &Service) -> String {
    a.version.load(Ordering::Acquire).to_string()
}
async fn version(State(a): State<App>) -> Json<String> {
    Json(revision(&a))
}
async fn watch(a: App, seconds: u64) {
    let mut failed = false;
    loop {
        tokio::time::sleep(Duration::from_secs(seconds)).await;
        let app = a.clone();
        let ok = matches!(
            tokio::task::spawn_blocking(move || refresh(&app, Trigger::Poll)).await,
            Ok(Ok(_))
        );
        if !ok && !failed {
            eprintln!("书库检查失败，将保留索引并重试")
        }
        failed = !ok;
    }
}
fn lookup(db: &Connection, id: &str) -> Result<Work> {
    use rusqlite::OptionalExtension;
    let local = db
        .query_row("SELECT info FROM works WHERE id=?", [id], |r| {
            r.get::<_, String>(0)
        })
        .optional()
        .map_err(|_| ERR)?
        .map(|s| serde_json::from_str(&s))
        .transpose()
        .map_err(|_| ERR)?;
    let active = db
        .query_row(
            "SELECT book,generation FROM git_books WHERE id=? AND book IS NOT NULL",
            [id],
            |r| Ok((r.get::<_, String>(0)?, r.get::<_, String>(1)?)),
        )
        .optional()
        .map_err(|_| ERR)?;
    if let Some((s, generation)) = active {
        let remote: Work = serde_json::from_str(&s).map_err(|_| ERR)?;
        Ok(remote.overlay(local, generation))
    } else {
        local.ok_or(MISS)
    }
}
fn info(db: &Connection, id: &str) -> Result<Value> {
    let w = lookup(db, id)?;
    let mut out = json!(w);
    if cast::graph(&w).is_some() {
        out["has_cast"] = json!(true);
    }
    for (i, it) in w.manga.iter().enumerate() {
        out["manga"][i]["pages"] = json!(
            it.files
                .iter()
                .map(|f| digest(f.as_os_str().as_encoded_bytes()))
                .collect::<Vec<_>>()
        );
    }
    let mut q = db
        .prepare("SELECT p.mode,item,page,ratio FROM progress p LEFT JOIN revisions r USING(id,mode) WHERE p.id=? ORDER BY COALESCE(r.seq,0),p.rowid")
        .map_err(|_| ERR)?;
    let mut rows = q.query([id]).map_err(|_| ERR)?;
    while let Some(r) = rows.next().map_err(|_| ERR)? {
        let (mode, key, page, ratio): (String, String, String, f64) = (
            r.get(0).unwrap(),
            r.get(1).unwrap(),
            r.get(2).unwrap(),
            r.get(3).unwrap(),
        );
        if let Some((i, item)) = w
            .items(&mode)
            .unwrap()
            .iter()
            .enumerate()
            .find(|(_, it)| it.key == key)
        {
            let p = item
                .files
                .iter()
                .position(|f| f.to_str() == Some(&page))
                .unwrap_or(0);
            out["last"] = json!(mode);
            out["positions"][mode] = json!({"index":i,"page":p,"ratio":ratio});
        }
    }
    let mut q = db
        .prepare("SELECT item FROM visited WHERE id=?")
        .map_err(|_| ERR)?;
    let keys = q
        .query_map([id], |r| r.get::<_, String>(0))
        .map_err(|_| ERR)?
        .collect::<rusqlite::Result<Vec<_>>>()
        .map_err(|_| ERR)?;
    let current: std::collections::HashSet<_> = w
        .novel
        .iter()
        .chain(&w.manga)
        .map(|it| it.key.as_str())
        .collect();
    out["visited"] = json!(
        keys.into_iter()
            .filter(|key| current.contains(key.as_str()))
            .collect::<Vec<_>>()
    );
    Ok(out)
}
async fn works(State(a): State<App>) -> Result<Json<Value>> {
    let db = a.db.lock().unwrap();
    let mut q = db
        .prepare("SELECT id FROM (SELECT id FROM works ORDER BY rowid) UNION ALL SELECT id FROM git_books WHERE book IS NOT NULL AND id NOT IN (SELECT id FROM works)")
        .map_err(|_| ERR)?;
    let mut list = vec![];
    for id in q
        .query_map([], |r| r.get::<_, String>(0))
        .map_err(|_| ERR)?
    {
        list.push(info(&db, &id.map_err(|_| ERR)?)?)
    }
    Ok(Json(
        json!({"root":a.root,"works":list,"version":revision(&a)}),
    ))
}
async fn detail(State(a): State<App>, Param(id): Param<String>) -> Result<Json<Value>> {
    Ok(Json(info(&a.db.lock().unwrap(), &id)?))
}
async fn cast_graph(
    State(a): State<App>,
    Param(id): Param<String>,
) -> Result<Json<&'static Value>> {
    let work = lookup(&a.db.lock().unwrap(), &id)?;
    cast::graph(&work).map(Json).ok_or(MISS)
}
async fn rescan(State(a): State<App>) -> Result<Json<usize>> {
    Ok(Json(
        tokio::task::spawn_blocking(move || refresh(&a, Trigger::Manual))
            .await
            .map_err(|_| ERR)??,
    ))
}
#[derive(Deserialize)]
struct Progress {
    id: String,
    mode: String,
    index: usize,
    page: usize,
    ratio: f64,
    key: String,
    file: Option<String>,
    page_key: Option<String>,
    scope: Option<String>,
    seq: Option<i64>,
}
fn scope(a: &Service, key: &str) -> String {
    digest(format!("pending/{key}/{}", a.root.display()))
}
async fn me(State(a): State<App>, headers: HeaderMap) -> Result<Json<Value>> {
    let key = session(&headers)?;
    let db = a.db.lock().unwrap();
    let (expiry, now, seq): (i64, f64, i64) = db
        .query_row(
            "SELECT expiry, unixepoch('subsec'), (SELECT COALESCE(MAX(seq),0) FROM revisions)
         FROM sessions WHERE key=? AND expiry>unixepoch()",
            [&key],
            |r| Ok((r.get(0)?, r.get(1)?, r.get(2)?)),
        )
        .map_err(|_| DENY)?;
    // Separate from the public progress scope. Never accepted for authentication.
    let image_key = digest(format!("image-cache/v1/{key}/{}", a.root.display()));
    Ok(Json(json!({
        "authenticated":true, "scope":scope(&a,&key), "expiry":expiry,
        "now":now, "seq":seq, "imageKey":image_key
    })))
}
async fn progress(
    State(a): State<App>,
    headers: HeaderMap,
    Json(p): Json<Progress>,
) -> Result<Code> {
    let key = session(&headers)?;
    let mut db = a.db.lock().unwrap();
    let tx = db.transaction().map_err(|_| ERR)?;
    tx.query_row(
        "SELECT 1 FROM sessions WHERE key=? AND expiry>unixepoch()",
        [&key],
        |_| Ok(()),
    )
    .map_err(|_| DENY)?;
    let w = lookup(&tx, &p.id)?;
    let items = w.items(&p.mode).ok_or(BAD)?;
    let item = items
        .get(p.index)
        .filter(|it| it.key == p.key)
        .or_else(|| items.iter().find(|it| it.key == p.key))
        .ok_or(BAD)?;
    if !(0.0..=1.0).contains(&p.ratio) {
        return Err(BAD);
    }
    let file = match (&p.page_key, &p.file) {
        (Some(k), _) if p.mode == "novel" && k == &item.key && p.page == 0 => &item.files[0],
        (Some(k), _) if p.mode == "manga" => {
            let matches = |f: &&PathBuf| digest(f.as_os_str().as_encoded_bytes()) == *k;
            item.files
                .get(p.page)
                .filter(matches)
                .or_else(|| item.files.iter().find(matches))
                .ok_or(BAD)?
        }
        (None, Some(f)) => item
            .files
            .get(p.page)
            .filter(|v| v.to_str() == Some(f.as_str()))
            .ok_or(BAD)?,
        _ => return Err(BAD),
    };
    // Separate clocks preserve both reading modes even when their requests arrive in reverse order.
    let seq = match (p.seq, p.scope) {
        (Some(n), Some(s)) if s == scope(&a, &key) && (1..9007199254740991).contains(&n) => n,
        (None, None) if p.file.is_some() => tx
            .query_row("SELECT COALESCE(MAX(seq),0)+1 FROM revisions", [], |r| {
                r.get(0)
            })
            .map_err(|_| ERR)?,
        _ => return Err(BAD),
    };
    let changed = tx
        .execute(
            "INSERT INTO revisions VALUES (?,?,?) ON CONFLICT(id,mode)
         DO UPDATE SET seq=excluded.seq WHERE excluded.seq>seq",
            params![p.id, p.mode, seq],
        )
        .map_err(|_| ERR)?;
    if changed != 0 {
        tx.execute(
            "INSERT OR REPLACE INTO progress VALUES (?,?,?,?,?)",
            params![p.id, p.mode, p.key, file.to_str(), p.ratio],
        )
        .map_err(|_| ERR)?;
    }
    // An out-of-order visit still counts, but cannot rewind the current page.
    tx.execute(
        "INSERT OR IGNORE INTO visited VALUES (?,?)",
        params![p.id, p.key],
    )
    .map_err(|_| ERR)?;
    tx.commit().map_err(|_| ERR)?;
    Ok(Code::NO_CONTENT)
}
// A reader may still be using an earlier directory order after a background import.
#[derive(Deserialize)]
struct Selection {
    v: Option<String>,
    key: Option<String>,
    page_key: Option<String>,
}
impl Selection {
    fn item<'a>(&self, items: &'a [Item], i: usize) -> Result<&'a Item> {
        match &self.key {
            None => items.get(i),
            Some(key) => items
                .get(i)
                .filter(|it| it.key == *key)
                .or_else(|| items.iter().find(|it| it.key == *key)),
        }
        .ok_or(MISS)
    }
}
async fn novel(
    State(a): State<App>,
    Param((id, i)): Param<(String, usize)>,
    Query(selection): Query<Selection>,
) -> Result<String> {
    tokio::task::spawn_blocking(move || {
        let w = lookup(&a.db.lock().unwrap(), &id)?;
        let c = selection.item(&w.novel, i)?;
        let s = read(&a.source.root(&a, &w, c.remote)?, &c.files[0]).ok_or(MISS)?;
        Ok(s.get(c.range[0]..c.range[1]).ok_or(MISS)?.trim().to_owned())
    })
    .await
    .map_err(|_| ERR)?
}
async fn picture(root: PathBuf, p: &Path, h: HeaderMap) -> Result<Response> {
    let path = safe(&root, p).ok_or(MISS)?;
    let file = tokio::fs::File::open(path).await.map_err(|_| MISS)?;
    let meta = file.metadata().await.map_err(|_| MISS)?;
    let tag = format!(
        "\"{}\"",
        digest(format!(
            "{}:{}:{}:{}",
            meta.ino(),
            meta.len(),
            meta.mtime(),
            meta.mtime_nsec()
        ))
    );
    let mime = match ext(p).as_str() {
        "jpg" => "image/jpeg",
        "png" => "image/png",
        "webp" => "image/webp",
        _ => return Err(MISS),
    };
    if h.get(IF_NONE_MATCH).is_some_and(|v| v == tag.as_str()) {
        return Ok((Code::NOT_MODIFIED, [(ETAG, tag)]).into_response());
    }
    Ok((
        [(CONTENT_TYPE, mime), (ETAG, &tag)],
        Body::from_stream(tokio_util::io::ReaderStream::new(file)),
    )
        .into_response())
}
async fn manga(
    State(a): State<App>,
    Param((id, i, j)): Param<(String, usize, usize)>,
    Query(selection): Query<Selection>,
    h: HeaderMap,
) -> Result<Response> {
    let w = lookup(&a.db.lock().unwrap(), &id)?;
    let item = selection.item(&w.manga, i)?;
    let file = match selection.page_key {
        None => item.files.get(j),
        Some(k) => {
            let matches = |f: &&PathBuf| digest(f.as_os_str().as_encoded_bytes()) == k;
            item.files
                .get(j)
                .filter(matches)
                .or_else(|| item.files.iter().find(matches))
        }
    }
    .ok_or(MISS)?;
    if let Some(v) = selection.v {
        let index = item.files.iter().position(|p| p == file).ok_or(MISS)?;
        if item.image_versions.get(index) != Some(&v) {
            return Err(Code::CONFLICT);
        }
    }
    picture(a.source.root(&a, &w, item.remote)?, file, h).await
}
async fn cover(State(a): State<App>, Param(id): Param<String>, h: HeaderMap) -> Result<Response> {
    let w = lookup(&a.db.lock().unwrap(), &id)?;
    let file = w.cover.as_ref().ok_or(MISS)?;
    let remote = w
        .manga
        .iter()
        .any(|it| it.remote && it.files.contains(file));
    picture(a.source.root(&a, &w, remote)?, file, h).await
}
#[derive(Deserialize)]
struct Login {
    password: String,
    #[serde(default)]
    remember: bool,
}
fn secure_cookie(h: &HeaderMap) -> bool {
    h.get("x-forwarded-proto").is_some_and(|v| v == "https")
        || env::var_os("READER_SECURE").is_some()
}
async fn login(State(a): State<App>, headers: HeaderMap, Json(l): Json<Login>) -> Result<Response> {
    let permit = a.clone();
    let _guard = permit
        .verification
        .try_acquire()
        .map_err(|_| Code::TOO_MANY_REQUESTS)?;
    let hash = a.hash.clone();
    tokio::task::spawn_blocking(move || {
        Argon2::default()
            .verify_password(l.password.as_bytes(), &PasswordHash::new(&hash).unwrap())
            .map_err(|_| DENY)
    })
    .await
    .map_err(|_| ERR)??;
    let token = digest(rand::random::<[u8; 32]>());
    let age = if l.remember { 2592000 } else { 86400 };
    let db = a.db.lock().unwrap();
    db.execute("DELETE FROM sessions WHERE expiry<=unixepoch()", [])
        .map_err(|_| ERR)?;
    db.execute(
        "INSERT INTO sessions VALUES (?,unixepoch()+?,?)",
        params![digest(&token), age, digest(&a.hash)],
    )
    .map_err(|_| ERR)?;
    let extra = if l.remember { "; Max-Age=2592000" } else { "" };
    let secure = if secure_cookie(&headers) {
        "; Secure"
    } else {
        ""
    };
    Ok((
        Code::NO_CONTENT,
        [(
            SET_COOKIE,
            format!("jy={token}; Path=/; HttpOnly; SameSite=Lax{extra}{secure}"),
        )],
    )
        .into_response())
}
fn session(h: &HeaderMap) -> Result<String> {
    h.get(COOKIE)
        .and_then(|v| v.to_str().ok())
        .and_then(|s| s.split(';').find_map(|c| c.trim().strip_prefix("jy=")))
        .map(digest)
        .ok_or(DENY)
}
async fn auth(State(a): State<App>, req: Request, next: Next) -> Result<Response> {
    let key = session(req.headers())?;
    a.db.lock()
        .unwrap()
        .query_row(
            "SELECT 1 FROM sessions WHERE key=? AND expiry>unixepoch() AND account=?",
            params![key, digest(&a.hash)],
            |_| Ok(()),
        )
        .map_err(|_| DENY)?;
    Ok(next.run(req).await)
}
async fn logout(State(a): State<App>, h: HeaderMap) -> Result<Response> {
    a.db.lock()
        .unwrap()
        .execute("DELETE FROM sessions WHERE key=?", [session(&h)?])
        .map_err(|_| ERR)?;
    let secure = if secure_cookie(&h) { "; Secure" } else { "" };
    Ok((
        Code::NO_CONTENT,
        [(
            SET_COOKIE,
            format!("jy=; Path=/; HttpOnly; SameSite=Lax; Max-Age=0{secure}"),
        )],
    )
        .into_response())
}
fn new_hash() -> std::result::Result<String, Box<dyn std::error::Error>> {
    let pass = rpassword::prompt_password("设置访问密码（至少 12 位） ")?;
    if pass.trim().chars().count() < 12 || rpassword::prompt_password("再次输入 ")? != pass {
        return Err("密码太短或不一致".into());
    }
    Ok(Argon2::default()
        .hash_password(pass.as_bytes(), &SaltString::generate(&mut OsRng))
        .map_err(|_| "哈希失败")?
        .to_string())
}

fn icon(mime: &'static str, bytes: &'static [u8]) -> impl IntoResponse {
    (
        [
            (CONTENT_TYPE, mime),
            (CACHE_CONTROL, "public, max-age=86400"),
        ],
        bytes,
    )
}

#[tokio::main]
async fn main() -> std::result::Result<(), Box<dyn std::error::Error>> {
    use std::io::Write;
    let init = match env::args().nth(1).as_deref() {
        Some("hash") => {
            println!("{}", new_hash()?);
            return Ok(());
        }
        Some("init") => true,
        None => false,
        _ => return Err("用法 jingyue [init|hash]".into()),
    };
    let root =
        PathBuf::from(env::var("READER_LIBRARY").unwrap_or("library".into())).canonicalize()?;
    if !root.is_dir() {
        return Err("书库须为目录".into());
    }
    let data = data_path(
        &root,
        Path::new(&env::var("READER_DATA").unwrap_or("data".into())),
    )?;
    // Apply private permissions before creating any runtime files.
    unsafe {
        libc::umask(0o077);
    }
    let config = data.join("password.argon2");
    if init {
        if env::var_os("READER_HASH").is_some() {
            return Err("请先取消 READER_HASH 环境变量".into());
        }
        if config.symlink_metadata().is_ok() {
            return Err("已配置密码，拒绝覆盖".into());
        }
        let hash = new_hash()?;
        fs::create_dir_all(&data)?;
        fs::File::create_new(config)?.write_all(hash.as_bytes())?;
        println!("密码已设置，可以启动静阅。");
        return Ok(());
    }
    let hash = match env::var("READER_HASH") {
        Ok(hash) => hash,
        Err(env::VarError::NotPresent) => {
            if !config
                .symlink_metadata()
                .is_ok_and(|m| m.is_file() && m.nlink() == 1)
            {
                return Err("请先运行 jingyue init 或设置 READER_HASH".into());
            }
            fs::read_to_string(config)?.trim().to_owned()
        }
        Err(e) => return Err(e.into()),
    };
    if !hash.starts_with("$argon2id$")
        || !PasswordHash::new(&hash).is_ok_and(|p| p.hash.is_some() && p.salt.is_some())
    {
        return Err("无效的 Argon2id 哈希".into());
    }
    let listener =
        tokio::net::TcpListener::bind(env::var("READER_ADDR").unwrap_or("127.0.0.1:7878".into()))
            .await?;
    fs::create_dir_all(&data)?;
    let db = Connection::open(data.join("app.db"))?;
    db.execute_batch("PRAGMA temp_store=MEMORY;
 CREATE TABLE IF NOT EXISTS works(id TEXT PRIMARY KEY,info TEXT);
 CREATE TABLE IF NOT EXISTS revisions(id TEXT,mode TEXT,seq INTEGER,PRIMARY KEY(id,mode));
 CREATE TABLE IF NOT EXISTS progress(id TEXT,mode TEXT,item TEXT,page TEXT,ratio REAL,PRIMARY KEY(id,mode));
 CREATE TABLE IF NOT EXISTS visited(id TEXT,item TEXT,PRIMARY KEY(id,item));
 CREATE TABLE IF NOT EXISTS sessions(key TEXT PRIMARY KEY,expiry INTEGER,account TEXT);")?;
    let a = Arc::new(Service {
        source: source::Source::new(&data, &db)?,
        root,
        db: Mutex::new(db),
        hash,
        verification: tokio::sync::Semaphore::new(2),
        scanning: Mutex::default(),
        version: AtomicU64::new(rand::random()),
    });
    let seconds = env::var("READER_SCAN_SECONDS")
        .unwrap_or_else(|_| "10".into())
        .parse::<u64>()
        .map_err(|_| "READER_SCAN_SECONDS 需要非负整数")?;
    if refresh(&a, Trigger::Startup).is_err() {
        if seconds == 0 {
            return Err("扫描失败".into());
        }
        eprintln!("启动扫描失败，将保留索引并重试");
    }
    if seconds > 0 {
        tokio::spawn(watch(a.clone(), seconds));
    }
    tokio::spawn(source::watch(a.clone()));
    let api = Router::new()
        .route("/sources", get(source::status).post(source::create))
        .route("/sources/{id}", put(source::edit).delete(source::disable))
        .route("/sources/{id}/sync", post(source::sync))
        .route("/me", get(me))
        .route("/logout", post(logout))
        .route("/works", get(works))
        .route("/version", get(version))
        .route("/rescan", post(rescan))
        .route("/works/{id}", get(detail))
        .route("/works/{id}/cast", get(cast_graph))
        .route("/works/{id}/novel/{chapter}", get(novel))
        .route("/works/{id}/manga/{episode}/{page}", get(manga))
        .route("/works/{id}/cover", get(cover))
        .route("/progress", put(progress))
        .route_layer(middleware::from_fn_with_state(a.clone(), auth))
        .route("/login", post(login));
    let policy = HeaderValue::from_static(
        "default-src 'self'; img-src 'self' blob:; style-src 'unsafe-inline'; frame-ancestors 'none'; base-uri 'none'; form-action 'self'",
    );
    let router = Router::new()
        .nest("/api", api)
        .route(
            "/",
            get(|| async { Html(include_str!("../web/index.html")) }),
        )
        .route(
            "/app.js",
            get(|| async {
                (
                    [(CONTENT_TYPE, "text/javascript; charset=utf-8")],
                    include_str!("../web/app.js"),
                )
            }),
        )
        .route(
            "/cast.js",
            get(|| async {
                (
                    [(CONTENT_TYPE, "text/javascript; charset=utf-8")],
                    include_str!("../web/cast.js"),
                )
            }),
        )
        .layer(SetResponseHeaderLayer::overriding(
            CACHE_CONTROL,
            HeaderValue::from_static("private, no-store"),
        ))
        .route(
            "/favicon.ico",
            get(|| async { icon("image/x-icon", include_bytes!("../web/favicon.ico")) }),
        )
        .route(
            "/favicon.svg",
            get(|| async { icon("image/svg+xml", include_bytes!("../web/favicon.svg")) }),
        )
        .route(
            "/apple-touch-icon.png",
            get(|| async { icon("image/png", include_bytes!("../web/apple-touch-icon.png")) }),
        )
        .with_state(a)
        .layer(DefaultBodyLimit::max(16384))
        .layer(SetResponseHeaderLayer::overriding(
            X_CONTENT_TYPE_OPTIONS,
            HeaderValue::from_static("nosniff"),
        ))
        .layer(SetResponseHeaderLayer::overriding(
            CONTENT_SECURITY_POLICY,
            policy,
        ));
    let addr = listener.local_addr()?;
    println!("静阅 http://{addr}");
    #[cfg(target_os = "macos")]
    if addr.ip().is_loopback() && env::var("JINGYUE_OPEN").as_deref() == Ok("1") {
        tokio::spawn(async move {
            let _ = tokio::process::Command::new("/usr/bin/open")
                .arg(format!("http://{addr}"))
                .status()
                .await;
        });
    }
    axum::serve(listener, router).await?;
    Ok(())
}
