use std::path::Path;
use std::{env, fs};

fn main() {
    engine_files();
    tauri_build::build()
}

/// Lists every Python file of the engine and its lock file for `files::engine_stamp`, which
/// includes their bytes: a list made by hand would miss a module added later.
fn engine_files() {
    let engine = Path::new(env!("CARGO_MANIFEST_DIR")).join("../../engine");
    let modules = engine.join("src/ftccad_engine");
    let lock = engine.join("requirements-windows.lock");
    println!("cargo:rerun-if-changed={}", modules.display());
    println!("cargo:rerun-if-changed={}", lock.display());
    let mut files: Vec<_> = fs::read_dir(&modules)
        .expect("the engine's source folder")
        .map(|entry| entry.expect("the engine's source folder").path())
        .filter(|path| path.extension().is_some_and(|ending| ending == "py"))
        .map(|path| (format!("ftccad_engine/{}", file_name(&path)), path))
        .collect();
    files.sort();
    files.push(("requirements-windows.lock".into(), lock));
    let entries: String = files
        .iter()
        .map(|(name, path)| {
            let path = path.to_str().expect("a path in UTF-8");
            format!("    ({name:?}, include_bytes!({path:?})),\n")
        })
        .collect();
    let code = format!("const ENGINE_FILES: &[(&str, &[u8])] = &[\n{entries}];\n");
    let out = Path::new(&env::var("OUT_DIR").unwrap()).join("engine_files.rs");
    fs::write(out, code).unwrap();
}

fn file_name(path: &Path) -> String {
    path.file_name().unwrap().to_str().unwrap().into()
}
