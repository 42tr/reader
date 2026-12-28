fn main() {
    println!("cargo:rerun-if-env-changed=JINGYUE_CAST");
    println!("cargo:rustc-check-cfg=cfg(private_cast)");
    if let Some(path) = std::env::var_os("JINGYUE_CAST") {
        let path = std::fs::canonicalize(path).expect("JINGYUE_CAST must be readable");
        println!("cargo:rerun-if-changed={}", path.display());
        println!("cargo:rustc-env=CAST_FILE={}", path.display());
        println!("cargo:rustc-cfg=private_cast");
    }
}
