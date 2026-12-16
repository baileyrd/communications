use communications_probe::{golden, harness::Metrics, Assertion, Uncertainty};
use communications_round3::{message, replay, request, schema, ARMS, WORDINGS};
use serde_json::{json, Value};

#[test]
fn neutral_wording_changes_only_the_uncertainty_example_and_rule() {
    let original = schema("original").unwrap();
    let neutral = schema("neutral").unwrap();
    assert_eq!(original, golden::RESPONSE_SCHEMA);
    assert!(!neutral.contains(r#""uncertainty":{"kind":"unknown"}"#));
    assert!(neutral.contains("when a confidence was given"));
    let changed = original
        .lines()
        .zip(neutral.lines())
        .filter(|(a, b)| a != b)
        .count();
    assert_eq!(original.lines().count(), neutral.lines().count());
    assert_eq!(changed, 2);
    assert!(schema("other").is_err());
}

#[test]
fn the_original_report_request_is_round_2s_direct_request() {
    for case in communications_round2::load().unwrap() {
        let source = std::str::from_utf8(case.source).unwrap();
        assert_eq!(
            request(&case, "report", "original").unwrap(),
            communications_round2::receiver_request(&case, "direct", source).unwrap()
        );
    }
}

#[test]
fn json_arms_carry_every_fact_and_only_one_copies_the_answer_shape() {
    for case in communications_round2::load().unwrap() {
        let shaped: Value = serde_json::from_str(&message(&case, "shaped").unwrap()).unwrap();
        let back: Vec<Assertion> = serde_json::from_value(shaped["assertions"].clone()).unwrap();
        assert_eq!(back, case.contract.assertions);
        let renamed: Value = serde_json::from_str(&message(&case, "renamed").unwrap()).unwrap();
        let claims = renamed["claims"].as_array().unwrap();
        assert_eq!(claims.len(), back.len());
        for (claim, a) in claims.iter().zip(&back) {
            assert_eq!(claim["ref"], a.id.as_str());
            match a.uncertainty {
                Uncertainty::Unknown => assert_eq!(claim["sureness_per_thousand"], "not stated"),
                Uncertainty::Confidence { permille } => {
                    assert_eq!(claim["sureness_per_thousand"], permille)
                }
            }
            for key in ["uncertainty", "provenance", "times", "subject", "object"] {
                assert!(claim.get(key).is_none(), "{key}");
            }
        }
        for arm in ARMS {
            for wording in WORDINGS {
                let text = String::from_utf8(request(&case, arm, wording).unwrap()).unwrap();
                assert!(!text.contains("\"expected\""));
                assert!(text.ends_with(&message(&case, arm).unwrap()));
            }
        }
    }
}

#[test]
fn replay_counts_kept_confidences_and_binds_the_request() {
    let cases = communications_round2::load().unwrap();
    let case = &cases[0];
    let perfect = case.reference.synthetic_perfect();
    let mut lazy = perfect.clone();
    for r in lazy["reconstruction"].as_array_mut().unwrap() {
        r["uncertainty"] = json!({"kind":"unknown"});
    }
    let line = |answer: &Value, arm: &str| {
        json!({
            "version":1,"trial_id":"t","case_id":case.reference.id,"role":"receiver","arm":arm,
            "message":null,
            "request_sha256":golden::digest(&request(case, "shaped", "neutral").unwrap()),
            "origin":"synthetic","response_json":answer.to_string(),"metrics":Metrics::default()
        })
        .to_string()
    };
    let good = &replay(&line(&perfect, "shaped+neutral"), &cases).unwrap()[0];
    assert!(good.confidences_stated > 0);
    assert_eq!(good.confidences_kept, good.confidences_stated);
    let bad = &replay(&line(&lazy, "shaped+neutral"), &cases).unwrap()[0];
    assert_eq!(bad.confidences_kept, 0);
    assert!(replay(&line(&perfect, "shaped+original"), &cases).is_err());
    let malformed = &replay(&line(&json!({}), "shaped+neutral"), &cases).unwrap()[0];
    assert_eq!(malformed.confidences_stated, 0);
}
