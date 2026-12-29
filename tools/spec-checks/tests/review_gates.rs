use std::process::Command;

fn run_suite(name: &str) {
    let output = Command::new("python3")
        .args(["-m", "unittest", "discover", "-s", "tests", "-p", name])
        .env("PYTHONPATH", "harness:tests")
        .current_dir(std::path::Path::new(env!("CARGO_MANIFEST_DIR")).join("../.."))
        .output()
        .expect("run Python regressions");
    assert!(
        output.status.success(),
        "{}\n{}",
        String::from_utf8_lossy(&output.stdout),
        String::from_utf8_lossy(&output.stderr)
    );
}

#[test]
fn review_device_gates() {
    run_suite("test_review_gates.py");
}

#[test]
fn review_scanner() {
    run_suite("test_review_scanner.py");
}
