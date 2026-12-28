use regex::Regex;
use serde::{Deserialize, Serialize};
use sha2::{Digest, Sha256};
use std::{
    fs,
    path::{Path, PathBuf},
    sync::LazyLock,
};

pub fn digest(b: impl AsRef<[u8]>) -> String {
    format!("{:x}", Sha256::digest(b))
}
pub fn safe(root: &Path, p: &Path) -> Option<PathBuf> {
    let path = root.join(p).canonicalize().ok()?;
    (path.starts_with(root) && path.is_file()).then_some(path)
}
use std::{io, os::unix::fs::MetadataExt};
fn children(root: &Path, p: &Path, dirs: bool) -> io::Result<Vec<PathBuf>> {
    let path = root.join(p);
    if !p.as_os_str().is_empty() {
        match path.symlink_metadata() {
            Err(e) if e.kind() == io::ErrorKind::NotFound => return Ok(vec![]),
            Err(e) => return Err(e),
            Ok(m) if !m.is_dir() => return Ok(vec![]),
            _ => {}
        }
    }
    let full = path.canonicalize()?;
    if !full.starts_with(root) {
        return Err(io::Error::other("目录越界"));
    }
    let mut paths = vec![];
    for entry in fs::read_dir(full)? {
        let e = entry?;
        if !e
            .file_name()
            .to_str()
            .is_some_and(|s| !s.starts_with('.') && !s.starts_with('~'))
        {
            continue;
        }
        let t = e.file_type()?;
        if if dirs { t.is_dir() } else { t.is_file() } {
            paths.push(p.join(e.file_name()))
        }
    }
    paths.sort_by_cached_key(|p| natural(p));
    Ok(paths)
}
fn natural(p: &Path) -> (String, String, PathBuf) {
    static NUM: LazyLock<Regex> = LazyLock::new(|| Regex::new("[0-9]+").unwrap());

    let s = name(p).to_lowercase();
    (
        NUM.replace_all(&s, |c: &regex::Captures| {
            let n = c[0].trim_start_matches('0');
            format!("{:010}{n}", n.len())
        })
        .into_owned(),
        s,
        p.to_owned(),
    )
}
fn name(p: &Path) -> String {
    p.file_name().unwrap().to_string_lossy().into_owned()
}
pub fn ext(p: &Path) -> String {
    p.extension()
        .unwrap_or_default()
        .to_string_lossy()
        .to_lowercase()
}
pub fn read(root: &Path, p: &Path) -> Option<String> {
    let b = fs::read(safe(root, p)?).ok()?;
    let b = b.strip_prefix(&[239, 187, 191]).unwrap_or(&b);
    let s = match std::str::from_utf8(b) {
        Ok(t) => t.into(),
        Err(_) => encoding_rs::GB18030.decode(b).0,
    };
    Some(s.replace("\r\n", "\n").replace('\r', "\n"))
}
#[derive(Serialize, Deserialize)]
pub struct Item {
    pub key: String,
    #[serde(default, skip_serializing_if = "Vec::is_empty")]
    pub image_versions: Vec<String>,
    #[serde(skip)]
    pub remote: bool,
    pub title: String,
    pub files: Vec<PathBuf>,
    pub range: [usize; 2],
}
#[derive(Serialize, Deserialize)]
pub struct Work {
    pub id: String,
    pub folder: PathBuf,
    #[serde(skip)]
    pub generation: Option<String>,
    pub title: String,
    author: String,
    summary: String,
    tags: Vec<String>,
    pub novel: Vec<Item>,
    pub manga: Vec<Item>,
    pub cover: Option<PathBuf>,
}
impl Work {
    pub fn overlay(mut self, local: Option<Self>, generation: String) -> Self {
        for item in self.novel.iter_mut().chain(&mut self.manga) {
            item.remote = true;
        }
        self.generation = Some(generation);
        let Some(mut book) = local else { return self };
        // Preserve local metadata, manual cover and any chapters absent on Git.
        fn merge(local: &mut Vec<Item>, mut additions: Vec<Item>) {
            if additions.is_empty() {
                return;
            }
            let keys: std::collections::HashSet<_> = additions.iter().map(|it| &it.key).collect();
            local.retain(|it| !keys.contains(&it.key));
            local.append(&mut additions);
            local.sort_by_cached_key(|it| {
                natural(if it.range[1] == 0 {
                    it.files[0].parent().unwrap()
                } else {
                    &it.files[0]
                })
            });
        }
        merge(&mut book.novel, self.novel);
        merge(&mut book.manga, self.manga);
        book.generation = self.generation;
        if book
            .cover
            .as_ref()
            .is_none_or(|p| p.parent() != Some(&book.folder))
        {
            book.cover = book.manga.first().map(|it| it.files[0].clone());
        }
        book
    }

    pub fn items(&self, mode: &str) -> Option<&[Item]> {
        match mode {
            "novel" => Some(&self.novel),
            "manga" => Some(&self.manga),
            _ => None,
        }
    }
}
fn chapters(p: PathBuf, s: &str) -> Vec<Item> {
    static HEAD: LazyLock<Regex> = LazyLock::new(|| {
        Regex::new(r"(?m)^[ \t　]*(第[ \t　]*[零〇一二三四五六七八九十百千万两壹贰叁0-9０-９]+[ \t　]*[章节回卷篇部集话][^\n]{0,80})$").unwrap()
    });
    let mut starts = vec![];
    if name(&p).eq_ignore_ascii_case("novel.txt") {
        for m in HEAD.find_iter(s) {
            starts.push((m.start(), m.as_str().trim().to_owned()))
        }
    }
    if starts.is_empty() {
        starts.push((0, p.file_stem().unwrap().to_string_lossy().into_owned()))
    } else if !s[..starts[0].0].trim().is_empty() {
        starts.insert(0, (0, "序言".into()))
    }
    let mut seen = std::collections::HashMap::new();
    starts
        .iter()
        .enumerate()
        .map(|(i, (a, t))| {
            let n = seen.entry(t).or_insert(0);
            *n += 1;
            Item {
                key: digest(format!("{}\0{t}\0{n}", p.display())),
                remote: false,
                image_versions: vec![],
                title: t.clone(),
                files: vec![p.clone()],
                range: [*a, starts.get(i + 1).map_or(s.len(), |v| v.0)],
            }
        })
        .collect()
}
#[derive(PartialEq, Eq)]
pub struct Files {
    folder: PathBuf,
    novel: Vec<PathBuf>,
    manga: Vec<(PathBuf, Vec<PathBuf>)>,
    meta: Option<PathBuf>,
    cover: Option<PathBuf>,
    stamps: Vec<(u64, u64, i64, i64, i64, i64)>,
}
pub fn snapshot(root: &Path) -> io::Result<Vec<Files>> {
    if root.canonicalize()? != root {
        return Err(io::Error::other("书库路径发生变化"));
    }
    let mut books = vec![];
    for folder in children(root, Path::new(""), true)? {
        let novel: Vec<_> = children(root, &folder.join("novel"), false)?
            .into_iter()
            .filter(|p| ext(p) == "txt")
            .collect();
        let mut manga = vec![];
        for dir in children(root, &folder.join("manga"), true)? {
            let pages: Vec<_> = children(root, &dir, false)?
                .into_iter()
                .filter(|p| matches!(ext(p).as_str(), "jpg" | "png" | "webp"))
                .collect();
            if !pages.is_empty() {
                manga.push((dir, pages))
            }
        }
        if novel.is_empty() && manga.is_empty() {
            continue;
        }
        let extras = children(root, &folder, false)?;
        let meta = extras.iter().find(|p| name(p) == "meta.toml").cloned();
        let cover = ["jpg", "png", "webp"]
            .map(|x| folder.join(format!("cover.{x}")))
            .into_iter()
            .find(|p| extras.contains(p));
        let mut stamps = vec![];
        for p in novel
            .iter()
            .chain(manga.iter().flat_map(|(_, v)| v))
            .chain(&meta)
            .chain(&cover)
        {
            let full = root.join(p).canonicalize()?;
            if !full.starts_with(root) {
                return Err(io::Error::other("文件越界"));
            }
            let m = full.metadata()?;
            if !m.is_file() {
                return Err(io::Error::other("文件正在变化"));
            }
            stamps.push((
                m.ino(),
                m.len(),
                m.mtime(),
                m.mtime_nsec(),
                m.ctime(),
                m.ctime_nsec(),
            ))
        }
        books.push(Files {
            folder,
            novel,
            manga,
            meta,
            cover,
            stamps,
        });
    }
    Ok(books)
}
pub fn scan(root: &Path, books: &[Files]) -> io::Result<Vec<Work>> {
    let mut works = vec![];
    let load = |p: &Path| read(root, p).ok_or_else(|| io::Error::other("文件不可读"));
    for files in books {
        let folder = files.folder.clone();
        let mut novel = vec![];
        for p in &files.novel {
            let s = load(p)?;
            if !s.trim().is_empty() {
                novel.extend(chapters(p.clone(), &s))
            }
        }
        // snapshot records novel stamps first, then each episode in page order.
        // Progress follows paths, whereas cached bytes also depend on metadata.
        let mut stamps = files.stamps.iter().skip(files.novel.len());
        let manga: Vec<_> = files
            .manga
            .iter()
            .map(|(p, pages)| Item {
                key: digest(p.as_os_str().as_encoded_bytes()),
                remote: false,
                image_versions: stamps
                    .by_ref()
                    .take(pages.len())
                    .map(|stamp| digest(format!("{stamp:?}")))
                    .collect(),
                title: name(p),
                files: pages.clone(),
                range: [0, 0],
            })
            .collect();
        if novel.is_empty() && manga.is_empty() {
            continue;
        }
        let meta = files
            .meta
            .as_deref()
            .map(load)
            .transpose()?
            .unwrap_or_default()
            .parse::<toml_edit::DocumentMut>()
            .unwrap_or_default();
        let field = |k: &str| {
            meta.get(k)
                .and_then(|v| v.as_str())
                .unwrap_or("")
                .trim()
                .to_owned()
        };
        let title = field("title");
        let tags = meta
            .get("tags")
            .and_then(|v| v.as_array())
            .into_iter()
            .flatten()
            .filter_map(|v| v.as_str().map(str::to_owned))
            .collect();
        let cover = files
            .cover
            .clone()
            .or_else(|| manga.first().map(|m| m.files[0].clone()));
        works.push(Work {
            id: digest(name(&folder)),
            title: if title.is_empty() {
                name(&folder)
            } else {
                title
            },
            folder,
            generation: None,
            author: field("author"),
            summary: field("summary"),
            tags,
            novel,
            manga,
            cover,
        })
    }
    Ok(works)
}

#[cfg(test)]
mod tests {
    use super::*;
    #[test]
    fn stable_after_inserting_chapter() {
        let old = chapters("novel.txt".into(), "第 2 章 归来\n你好\n第 2 章 归来\n再见");
        let new = chapters(
            "novel.txt".into(),
            "序\n第一章\n内容\n第 2 章 归来\n你好\n第 2 章 归来\n再见",
        );
        assert_eq!(old.len(), 2);
        assert_ne!(old[0].key, old[1].key);
        assert_eq!(old[1].key, new[3].key);
        assert_eq!(new[0].title, "序言");
    }
    #[test]
    fn only_novel_txt_is_split() {
        let text = "第一章\n甲\n第二章\n乙";
        assert_eq!(chapters("002.txt".into(), text).len(), 1);
        let parts = chapters("novel.txt".into(), text);
        let [a, b] = parts[1].range;
        assert_eq!(&text[a..b], "第二章\n乙");
        assert_eq!(chapters("novel.txt".into(), "无标题").len(), 1);
    }
    #[test]
    fn sample_and_boundary() {
        let tmp = std::env::temp_dir().join(format!("jingyue-{}", rand::random::<u64>()));
        let book = tmp.join("潮汐邮局");
        fs::create_dir_all(book.join("novel")).unwrap();
        fs::write(book.join("novel/novel.txt"), "序言\n第一章\n第二章\n第三章").unwrap();
        for n in [2, 10] {
            let m = book.join(format!("manga/第{n}话"));
            fs::create_dir_all(&m).unwrap();
            fs::write(m.join("1.jpg"), "image").unwrap()
        }
        let root = tmp.canonicalize().unwrap();
        let works = scan(&root, &snapshot(&root).unwrap()).unwrap();
        assert_eq!(works[0].manga[0].title, "第2话");
        assert!(
            works
                .iter()
                .any(|w| w.title == "潮汐邮局" && w.manga.len() == 2 && w.novel.len() == 4)
        );
        assert!(
            safe(
                &book.canonicalize().unwrap().join("novel"),
                Path::new("../manga/第2话/1.jpg")
            )
            .is_none()
        );
        fs::remove_dir_all(tmp).unwrap();
    }
}
