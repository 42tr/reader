// The optional supplement lives outside the index and is never serialized into it.
use crate::library::Work;
use serde::Deserialize;
use serde_json::Value;
use std::sync::LazyLock;

#[derive(Deserialize)]
struct Supplement {
    title: String,
    folder: String,
    pages: Vec<usize>,
    graph: Value,
}

impl Supplement {
    fn matches(&self, work: &Work) -> bool {
        // A pinned edition may be extended at the end. Every referenced page
        // must still occur at exactly its original episode and page index.
        let count = if work.generation.is_some() {
            self.pages.len()
        } else {
            work.manga.len()
        };
        if work.generation.is_some() {
            let hashes = work
                .manga
                .iter()
                .take(count)
                .flat_map(|m| &m.image_versions)
                .cloned()
                .collect::<String>();
            if option_env!("JINGYUE_CAST_EDITION") != Some(crate::library::digest(hashes).as_str())
            {
                return false;
            }
        }
        self.title == work.title
            && work.folder.as_os_str() == self.folder.as_str()
            && !self.pages.is_empty()
            && self
                .pages
                .iter()
                .copied()
                .eq(work.manga.iter().take(count).map(|m| m.files.len()))
            && self.graph["nodes"]
                .as_array()
                .is_some_and(|v| !v.is_empty())
            && self.graph["edges"]
                .as_array()
                .is_some_and(|v| !v.is_empty())
    }
}

#[cfg(private_cast)]
const DATA: &str = include_str!(env!("CAST_FILE"));
#[cfg(not(private_cast))]
const DATA: &str = "";

pub fn graph(work: &Work) -> Option<&'static Value> {
    static BOOK: LazyLock<Option<Supplement>> = LazyLock::new(|| serde_json::from_str(DATA).ok());
    BOOK.as_ref().filter(|b| b.matches(work)).map(|b| &b.graph)
}

#[cfg(test)]
mod tests {
    use super::*;
    use serde_json::json;

    #[test]
    fn supplement_requires_exact_edition() {
        let mut book = Supplement {
            title: "A".into(),
            folder: "series".into(),
            pages: vec![1, 2],
            graph: json!({"nodes":[{}], "edges":[{}]}),
        };
        let work: Work = serde_json::from_value(json!({
            "id":"1","folder":"series","title":"A","author":"","summary":"","tags":[],
            "novel":[],"manga":[
                {"title":"1","key":"one","files":["a"],"range":[0,0]},
                {"title":"2","key":"two","files":["b","c"],"range":[0,0]}
            ]
        }))
        .unwrap();
        assert!(book.matches(&work));
        book.title = "A (alternate)".into();
        assert!(!book.matches(&work));
        book.title = "A".into();
        book.folder = "series-alt".into();
        assert!(!book.matches(&work));
        book.folder = "series".into();
        book.pages.reverse();
        assert!(!book.matches(&work));
        book.pages = vec![1, 2, 3];
        assert!(!book.matches(&work));
        book.pages.pop();
        book.graph["nodes"] = json!([]);
        assert!(!book.matches(&work));
        #[cfg(not(private_cast))]
        assert!(graph(&work).is_none());
    }
}
