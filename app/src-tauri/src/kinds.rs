//! What kind of CAD file some bytes are, told by the content alone: another laptop gets a
//! robot's files from the server as bytes without a name.
//!
//! `engine/src/ftccad_engine/kinds.py` has the same rules and decides again, also for what is
//! inside a zip; these here refuse a wrong file at once, before it is copied.
//! `protocol/fixtures/cad/kinds.json` pins both.

use std::ops::ControlFlow;

/// How much of a file's start `kind_of` needs.
pub const START_BYTES: usize = 64 * 1024;

#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum Kind {
    Step,
    Iges,
    Brep,
    Stl,
    Obj,
    Glb,
    /// It may hold any of the others, or be a 3MF file. The engine looks inside.
    Zip,
    Gzip,
}

/// The units that the user can pick for a file that has none of its own.
#[derive(Debug, Clone, Copy, PartialEq, Eq, serde::Deserialize)]
#[serde(rename_all = "lowercase")]
pub enum Unit {
    Mm,
    In,
    M,
}

impl Unit {
    /// The line that the app puts before the bytes of a file whose units were picked. So the
    /// choice has its own SHA-256, and every laptop that gets the file reads it the same way.
    pub fn mark(self) -> &'static [u8] {
        match self {
            Unit::Mm => b"FTCCAD-UNITS mm\n",
            Unit::In => b"FTCCAD-UNITS in\n",
            Unit::M => b"FTCCAD-UNITS m\n",
        }
    }
}

/// How many bytes at the start are such a line.
pub fn mark_length(start: &[u8]) -> usize {
    [Unit::Mm, Unit::In, Unit::M]
        .map(Unit::mark)
        .iter()
        .find(|mark| start.starts_with(mark))
        .map_or(0, |mark| mark.len())
}

const STL_HEAD: usize = 84;
const STL_TRIANGLE: u64 = 50;

/// The kind of a file of `size` bytes that begins with `start` (`START_BYTES` of it, or all).
pub fn kind_of(start: &[u8], size: u64) -> Option<Kind> {
    if start.starts_with(b"ISO-10303-21;") {
        Some(Kind::Step)
    } else if start.starts_with(b"glTF") {
        (start.get(4..8) == Some(&[2, 0, 0, 0])).then_some(Kind::Glb)
    } else if start.starts_with(b"PK\x03\x04") {
        Some(Kind::Zip)
    } else if start.starts_with(b"\x1f\x8b") {
        Some(Kind::Gzip)
    } else if is_iges(start) {
        Some(Kind::Iges)
    } else if is_brep(start) {
        Some(Kind::Brep)
    } else if is_binary_stl(start, size) || is_text_stl(start) {
        Some(Kind::Stl)
    } else {
        is_obj(start, size).then_some(Kind::Obj)
    }
}

/// The first line has 72 characters, then "S" and its number, 1.
fn is_iges(start: &[u8]) -> bool {
    let Some(line) = start.split(|b| *b == b'\n').next() else {
        return false;
    };
    let line = line.strip_suffix(b"\r").unwrap_or(line);
    start.len() > line.len()
        && line.len() == 80
        && line[72] == b'S'
        && line[73..79].iter().all(|b| matches!(b, b' ' | b'0'))
        && line[79] == b'1'
        && !line[..72].contains(&b'\r')
}

fn is_brep(start: &[u8]) -> bool {
    let start = start.trim_ascii_start();
    let start = start
        .strip_prefix(b"DBRep_DrawableShape")
        .map_or(start, <[u8]>::trim_ascii_start);
    let start = start.strip_prefix(b"Open ").unwrap_or(start);
    (start.strip_prefix(b"CASCADE Topology V"))
        .and_then(<[u8]>::first)
        .is_some_and(u8::is_ascii_digit)
}

/// It has no name for itself, but its size follows from the number of triangles.
fn is_binary_stl(start: &[u8], size: u64) -> bool {
    start.len() >= STL_HEAD && {
        let triangles = u32::from_le_bytes(start[80..STL_HEAD].try_into().unwrap());
        size == STL_HEAD as u64 + STL_TRIANGLE * u64::from(triangles)
    }
}

/// "solid", a name, and in the next line that has anything "facet normal" or "endsolid".
fn is_text_stl(start: &[u8]) -> bool {
    let mut lines = start.trim_ascii_start().splitn(2, |b| *b == b'\n');
    let (Some(first), Some(rest)) = (lines.next(), lines.next()) else {
        return false;
    };
    let is_word = |word: Option<&[u8]>, wanted: &str| {
        word.is_some_and(|word| word.eq_ignore_ascii_case(wanted.as_bytes()))
    };
    let mut words = words(rest);
    let first_word = first
        .split(|b| !b.is_ascii_alphanumeric() && *b != b'_')
        .next();
    if !is_word(first_word, "solid") {
        return false;
    }
    let word = words.next();
    is_word(word, "endsolid") || (is_word(word, "facet") && is_word(words.next(), "normal"))
}

fn words(text: &[u8]) -> impl Iterator<Item = &[u8]> {
    text.split(u8::is_ascii_whitespace)
        .filter(|word| !word.is_empty())
}

/// Only lines that OBJ has, with a corner among them: OBJ has no first line of its own.
fn is_obj(start: &[u8], size: u64) -> bool {
    const WORDS: &[&str] = &[
        "v",
        "vt",
        "vn",
        "vp",
        "f",
        "l",
        "p",
        "o",
        "g",
        "s",
        "mg",
        "mtllib",
        "usemtl",
        "usemap",
        "maplib",
        "bevel",
        "c_interp",
        "d_interp",
        "lod",
        "shadow_obj",
        "trace_obj",
    ];
    // A start that isn't all of the file may end in the middle of a line.
    let whole = if size > start.len() as u64 {
        let end = start.iter().rposition(|b| *b == b'\n').unwrap_or(0);
        &start[..end]
    } else {
        start
    };
    let found = whole
        .split(|b| matches!(b, b'\n' | b'\r'))
        .try_fold(false, |found, line| {
            let mut words = words(line);
            match words.next() {
                None => ControlFlow::Continue(found),
                Some(word) if word.starts_with(b"#") => ControlFlow::Continue(found),
                Some(word) if WORDS.iter().any(|known| known.as_bytes() == word) => {
                    let is_corner =
                        word == b"v" && words.take(3).filter(|w| is_number(w)).count() == 3;
                    ControlFlow::Continue(found || is_corner)
                }
                Some(_) => ControlFlow::Break(()),
            }
        });
    found == ControlFlow::Continue(true)
}

/// Digits, not "nan" or "infinity", which Rust would take too.
fn is_number(word: &[u8]) -> bool {
    std::str::from_utf8(word).is_ok_and(|text| {
        text.contains(|c: char| c.is_ascii_digit()) && text.parse::<f64>().is_ok()
    })
}

#[cfg(test)]
mod tests {
    use serde_json::Value;

    use super::*;

    /// The names of the engine, which `kinds.json` has.
    fn name(kind: Kind) -> &'static str {
        match kind {
            Kind::Step => "step",
            Kind::Iges => "iges",
            Kind::Brep => "brep",
            Kind::Stl => "stl",
            Kind::Obj => "obj",
            Kind::Glb => "glb",
            Kind::Zip => "zip",
            Kind::Gzip => "gzip",
        }
    }

    #[test]
    fn the_kind_is_told_by_the_content_as_the_engine_tells_it() {
        let rows: Vec<Value> =
            serde_json::from_str(include_str!("../../../protocol/fixtures/cad/kinds.json"))
                .unwrap();
        assert!(rows.len() > 20);
        for row in rows {
            // One character for each byte.
            let start: Vec<u8> = (row["start"].as_str().unwrap().chars())
                .map(|c| u8::try_from(u32::from(c)).unwrap())
                .collect();
            let found = kind_of(&start, row["size"].as_u64().unwrap()).map(name);
            assert_eq!(found, row["kind"].as_str(), "{}", row["name"]);
        }
    }

    #[test]
    fn only_the_start_of_a_big_file_is_needed() {
        let text = [b"# comment\n".repeat(100), b"v 0 0 0\n".repeat(100_000)].concat();
        let start = &text[..START_BYTES];
        assert_eq!(kind_of(start, text.len() as u64), Some(Kind::Obj));
    }

    #[test]
    fn a_mark_is_one_of_the_three_lines() {
        for (start, length) in [
            (&b"FTCCAD-UNITS in\nsolid"[..], 16),
            (b"FTCCAD-UNITS mm\n", 16),
            (b"FTCCAD-UNITS m\nglTF", 15),
            (b"FTCCAD-UNITS furlong\n", 0),
            (b"solid", 0),
            (b"", 0),
        ] {
            assert_eq!(mark_length(start), length, "{start:?}");
        }
    }
}
