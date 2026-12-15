use communications_probe::{
    fixture,
    golden::{self, score},
    harness::Metrics,
    Object,
};
use communications_round2::{compact, load, receiver_request, replay, sender_request, ARMS};

#[test]
fn compact_text_round_trips_every_contract() {
    let mut contracts = vec![fixture()];
    for set in [golden::load_expanded(), load()] {
        contracts.extend(set.unwrap().into_iter().map(|c| c.contract));
    }
    assert_eq!(contracts.len(), 73);
    for c in contracts {
        let text = compact::encode(&c).unwrap();
        let back = compact::decode(&text).unwrap();
        assert_eq!(back.canonical_json().unwrap(), c.canonical_json().unwrap());
    }
}

#[test]
fn compact_text_keeps_awkward_strings_and_rejects_damage() {
    for text in [
        "a b",
        "@x",
        "?",
        "q\"uote",
        "line\nbreak",
        "",
        "x,y/z=w",
        "\u{2028}",
    ] {
        let mut a = fixture().assertions[0].clone();
        a.object = Object::Text(text.into());
        a.subject = "two words".into();
        a.provenance.evidence = ["e 1".to_string(), "e2".to_string()].into();
        let line = compact::assertion_line(&a);
        assert_eq!(compact::parse_assertion_line(&line).unwrap(), a, "{line}");
    }
    let good = compact::assertion_line(&fixture().assertions[0]);
    for bad in [
        format!("{good} "),
        good.replace(" conf=", " confidence="),
        good.replace(" how=", " method="),
        good.split(" t=").next().unwrap().to_string(),
    ] {
        assert!(compact::parse_assertion_line(&bad).is_err(), "{bad}");
    }
}

#[test]
fn round2_cases_are_larger_and_scoreable() {
    let cases = load().unwrap();
    assert_eq!(cases.len(), 12);
    for case in &cases {
        let n = case.reference.facts.len();
        assert!((8..=20).contains(&n), "{}", case.reference.id);
        assert!(case.reference.questions.len() >= 3);
        let perfect = case.reference.synthetic_perfect().to_string();
        assert_eq!(
            score(&case.reference, perfect.as_bytes()).fidelity,
            Some(1.0)
        );
        let source = std::str::from_utf8(case.source).unwrap();
        for fact in &case.reference.facts {
            assert!(source.contains(&fact.id));
        }
    }
}

#[test]
fn requests_hide_what_each_side_must_not_see() {
    let case = &load().unwrap()[0];
    let source = std::str::from_utf8(case.source).unwrap();
    for arm in ARMS {
        let sent = String::from_utf8(sender_request(case, arm).unwrap()).unwrap();
        assert!(sent.ends_with(source));
        for q in &case.reference.questions {
            assert!(!sent.contains(&q.prompt));
        }
        let got = String::from_utf8(receiver_request(case, arm, "THE MESSAGE").unwrap()).unwrap();
        assert!(got.ends_with("THE MESSAGE"));
        assert!(!got.contains("Authored synthetic report"));
        assert!(!got.contains("\"expected\""));
    }
}

#[test]
fn replay_binds_each_receiver_request_to_its_message() {
    let cases = load().unwrap();
    let case = &cases[0];
    let message = "a made-up message";
    let line = |arm: &str, carried: &str| {
        serde_json::json!({
            "version":1,"trial_id":"t","case_id":case.reference.id,"role":"receiver","arm":arm,
            "message":carried,
            "request_sha256":golden::digest(&receiver_request(case, arm, message).unwrap()),
            "origin":"synthetic","response_json":case.reference.synthetic_perfect().to_string(),
            "metrics":Metrics::default()
        })
        .to_string()
    };
    let rows = replay(&line("json", message), &cases).unwrap();
    assert_eq!(rows[0].score.as_ref().unwrap().fidelity, Some(1.0));
    assert!(replay(&line("json", "another message"), &cases).is_err());
    assert!(replay("", &cases).is_err());
}
