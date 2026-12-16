//! M04 (#797): the Rust codecs against the independent Python implementation's vectors.
//! `M04_WRITE=1 cargo test --test m04_interop` rewrites fixtures/m04/positive.json.
use base64::{engine::general_purpose::STANDARD, Engine};
use communications_probe::{codec::Encoding, Contract};
use serde_json::{json, Value};
use std::{fs, path::PathBuf};

fn root() -> PathBuf {
    PathBuf::from(env!("CARGO_MANIFEST_DIR"))
}

fn load(name: &str) -> Vec<Value> {
    let text = fs::read_to_string(root().join("fixtures/m04").join(name)).unwrap();
    serde_json::from_str(&text).unwrap()
}

fn sources() -> Vec<(String, Contract)> {
    let mut paths = vec![
        root().join("fixtures/contract.json"),
        root().join("fixtures/m04/extremes.contract.json"),
    ];
    let mut golden: Vec<_> = fs::read_dir(root().join("fixtures/golden"))
        .unwrap()
        .map(|e| e.unwrap().path())
        .filter(|p| p.to_string_lossy().ends_with(".contract.json"))
        .collect();
    golden.sort();
    paths.extend(golden);
    paths
        .into_iter()
        .map(|p| {
            let c = Contract::from_json(&fs::read(&p).unwrap()).unwrap();
            (p.file_name().unwrap().to_string_lossy().into_owned(), c)
        })
        .collect()
}

#[test]
fn positive_vectors_are_current_rust_output() {
    let rows: Vec<Value> = sources()
        .iter()
        .map(|(name, c)| {
            json!({
                "name": name,
                "json": String::from_utf8(Encoding::Json.encode(c).unwrap()).unwrap(),
                "csr_b64": STANDARD.encode(Encoding::Records.encode(c).unwrap()),
                "cbor_b64": STANDARD.encode(Encoding::Cbor.encode(c).unwrap()),
            })
        })
        .collect();
    let path = root().join("fixtures/m04/positive.json");
    if std::env::var_os("M04_WRITE").is_some() {
        fs::write(&path, serde_json::to_string_pretty(&rows).unwrap() + "\n").unwrap();
    }
    assert_eq!(load("positive.json"), rows, "regenerate with M04_WRITE=1");
}

#[test]
fn negative_vectors_are_rejected() {
    let rows = load("negative.json");
    assert!(rows.len() > 80);
    for r in rows {
        let bytes = STANDARD.decode(r["b64"].as_str().unwrap()).unwrap();
        let enc = match r["format"].as_str().unwrap() {
            "json" => Encoding::Json,
            _ => Encoding::Records,
        };
        assert!(enc.decode(&bytes).is_err(), "accepted: {r}");
    }
}

#[test]
fn semantic_mutants_decode_to_python_canonical_forms() {
    for r in load("mutants.json") {
        let c = Encoding::Json
            .decode(r["input"].as_str().unwrap().as_bytes())
            .unwrap();
        let json = Encoding::Json.encode(&c).unwrap();
        assert_eq!(
            json,
            r["canonical"].as_str().unwrap().as_bytes(),
            "{}",
            r["name"]
        );
        let csr = STANDARD.encode(Encoding::Records.encode(&c).unwrap());
        assert_eq!(csr, r["csr_b64"].as_str().unwrap(), "{}", r["name"]);
        let back = Encoding::Records
            .decode(&STANDARD.decode(csr).unwrap())
            .unwrap();
        assert_eq!(Encoding::Json.encode(&back).unwrap(), json);
    }
}

#[test]
fn lenient_but_valid_json_inputs_normalize_identically() {
    for r in load("accept.json") {
        let bytes = STANDARD.decode(r["b64"].as_str().unwrap()).unwrap();
        let c = Encoding::Json.decode(&bytes).unwrap();
        let json = Encoding::Json.encode(&c).unwrap();
        assert_eq!(
            json,
            r["canonical"].as_str().unwrap().as_bytes(),
            "{}",
            r["name"]
        );
    }
}

#[test]
fn section_count_limit_is_4096_in_every_encoding() {
    let mut c =
        Contract::from_json(&fs::read(root().join("fixtures/contract.json")).unwrap()).unwrap();
    let kind = c.entities["observer"].clone();
    for i in 0..4096 - c.entities.len() {
        c.entities.insert(format!("x{i:05}"), kind.clone());
    }
    assert_eq!(c.entities.len(), 4096);
    for enc in Encoding::ALL {
        assert_eq!(enc.decode(&enc.encode(&c).unwrap()).unwrap(), c);
    }
    c.entities.insert("zzz".into(), kind);
    // The cap is a CSR/1 rule only: JSON and CBOR carry the same contract.
    for enc in [Encoding::Json, Encoding::Cbor] {
        assert_eq!(enc.decode(&enc.encode(&c).unwrap()).unwrap(), c);
    }
    assert!(Encoding::Records.encode(&c).is_err());
}
