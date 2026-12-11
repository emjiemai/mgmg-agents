// Rebuild when the pages or the catalog change: both are compiled into the binary.
fn main() {
    println!("cargo:rerun-if-changed=web/out");
    println!("cargo:rerun-if-changed=catalog/platforms.json");
}
