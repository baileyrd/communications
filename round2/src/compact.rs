//! Compact text form of the contract: one line per record, readable without decoding.
//! Used by the round 2 handoff (#795). This is a local experiment format, not a standard.
use communications_probe::{
    codec::MAX_PAYLOAD_BYTES, Assertion, Contract, Entity, Evidence, Method, Object, Provenance,
    Relation, Times, Uncertainty,
};
use std::collections::{BTreeMap, BTreeSet};

/// The assertion-line grammar, as given to models. Kept next to the parser it describes.
pub const LINE_FORMAT: &str = "`a ID SUBJECT RELATION VALUE by=ASSERTER how=observed|reported|inferred ev=E1,E2 t=EVENT/RECORD/INTERPRETATION conf=PERMILLE`. VALUE is true or false (boolean), a bare integer, a double-quoted JSON string (text) or @ID (entity). EVENT is ? when unknown. conf is ? when no confidence was given. Double-quote any id containing a space or one of , = / \" @.";

pub(crate) fn bound(len: usize) -> Result<(), String> {
    if len > MAX_PAYLOAD_BYTES {
        Err("text exceeds 1 MiB limit".into())
    } else {
        Ok(())
    }
}

fn atom(s: &str) -> String {
    if s.chars().any(|c| c.is_whitespace() || ",=/\"@".contains(c)) {
        quoted(s)
    } else {
        s.into()
    }
}
fn quoted(s: &str) -> String {
    serde_json::Value::String(s.into()).to_string()
}

pub fn assertion_line(a: &Assertion) -> String {
    let value = match &a.object {
        Object::Entity(id) => format!("@{}", atom(id)),
        Object::Boolean(v) => v.to_string(),
        Object::Text(v) => quoted(v),
        Object::Integer(v) => v.to_string(),
    };
    let method = match a.provenance.method {
        Method::Observed => "observed",
        Method::Reported => "reported",
        Method::Inferred => "inferred",
    };
    let evidence: Vec<_> = a.provenance.evidence.iter().map(|e| atom(e)).collect();
    let event = a.times.event_ms.map_or("?".into(), |v| v.to_string());
    let confidence = match a.uncertainty {
        Uncertainty::Unknown => "?".into(),
        Uncertainty::Confidence { permille } => permille.to_string(),
    };
    format!(
        "a {} {} {} {value} by={} how={method} ev={} t={event}/{}/{} conf={confidence}",
        atom(&a.id),
        atom(&a.subject),
        atom(&a.predicate),
        atom(&a.provenance.asserted_by),
        evidence.join(","),
        a.times.record_ms,
        a.times.interpretation_ms,
    )
}

pub fn encode(c: &Contract) -> Result<String, String> {
    c.validate()?;
    let mut out = format!("version {}\n", atom(&c.version));
    for (id, e) in &c.entities {
        out.push_str(&format!("entity {} {}\n", atom(id), atom(&e.kind)));
    }
    for (id, r) in &c.relations {
        out.push_str(&format!(
            "relation {} {} {}\n",
            atom(id),
            atom(&r.subject_kind),
            atom(&r.object_kind)
        ));
    }
    for (id, e) in &c.evidence {
        out.push_str(&format!(
            "evidence {} {} {}\n",
            atom(id),
            atom(&e.sha256),
            quoted(&e.locator)
        ));
    }
    let mut assertions: Vec<_> = c.assertions.iter().collect();
    assertions.sort_by(|a, b| a.id.cmp(&b.id));
    for a in assertions {
        out.push_str(&assertion_line(a));
        out.push('\n');
    }
    bound(out.len())?;
    Ok(out)
}

struct Cursor<'a>(&'a str);
impl<'a> Cursor<'a> {
    fn eat(&mut self, prefix: &str) -> Result<(), String> {
        self.0 = self
            .0
            .strip_prefix(prefix)
            .ok_or_else(|| format!("expected {prefix:?}"))?;
        Ok(())
    }
    fn string(&mut self) -> Result<String, String> {
        let mut stream = serde_json::Deserializer::from_str(self.0).into_iter::<String>();
        let value = stream
            .next()
            .ok_or("missing string")?
            .map_err(|e| e.to_string())?;
        self.0 = &self.0[stream.byte_offset()..];
        Ok(value)
    }
    /// A quoted string, or everything up to the next space, comma or slash.
    fn atom(&mut self) -> Result<String, String> {
        if self.0.starts_with('"') {
            return self.string();
        }
        let end = self.0.find([' ', ',', '/']).unwrap_or(self.0.len());
        let (head, tail) = self.0.split_at(end);
        if head.is_empty() {
            return Err("empty field".into());
        }
        self.0 = tail;
        Ok(head.into())
    }
    fn field(&mut self, prefix: &str) -> Result<String, String> {
        self.eat(prefix)?;
        self.atom()
    }
    fn end(&self) -> Result<(), String> {
        if self.0.is_empty() {
            Ok(())
        } else {
            Err("trailing text on line".into())
        }
    }
}

fn number<T: std::str::FromStr>(s: &str) -> Result<T, String> {
    s.parse().map_err(|_| format!("not a number: {s:?}"))
}

pub fn parse_assertion_line(line: &str) -> Result<Assertion, String> {
    let mut c = Cursor(line);
    let id = c.field("a ")?;
    let subject = c.field(" ")?;
    let predicate = c.field(" ")?;
    c.eat(" ")?;
    let object = if c.0.starts_with('@') {
        Object::Entity(c.field("@")?)
    } else if c.0.starts_with('"') {
        Object::Text(c.string()?)
    } else {
        match c.atom()?.as_str() {
            "true" => Object::Boolean(true),
            "false" => Object::Boolean(false),
            other => Object::Integer(number(other)?),
        }
    };
    let asserted_by = c.field(" by=")?;
    let method = match c.field(" how=")?.as_str() {
        "observed" => Method::Observed,
        "reported" => Method::Reported,
        "inferred" => Method::Inferred,
        _ => return Err("unknown method".into()),
    };
    let mut evidence = BTreeSet::new();
    let mut next = c.field(" ev=")?;
    loop {
        if !evidence.insert(next) {
            return Err("duplicate evidence reference".into());
        }
        if !c.0.starts_with(',') {
            break;
        }
        next = c.field(",")?;
    }
    let event = c.field(" t=")?;
    let event_ms = if event == "?" {
        None
    } else {
        Some(number(&event)?)
    };
    let record_ms = number(&c.field("/")?)?;
    let interpretation_ms = number(&c.field("/")?)?;
    let confidence = c.field(" conf=")?;
    let uncertainty = if confidence == "?" {
        Uncertainty::Unknown
    } else {
        Uncertainty::Confidence {
            permille: number(&confidence)?,
        }
    };
    c.end()?;
    Ok(Assertion {
        id,
        subject,
        predicate,
        object,
        uncertainty,
        provenance: Provenance {
            asserted_by,
            method,
            evidence,
        },
        times: Times {
            event_ms,
            record_ms,
            interpretation_ms,
        },
    })
}

fn unique<V>(map: &mut BTreeMap<String, V>, id: String, value: V) -> Result<(), String> {
    match map.insert(id, value) {
        None => Ok(()),
        Some(_) => Err("duplicate record id".into()),
    }
}

/// The whole contract back from `encode`'s output; validated before it is returned.
pub fn decode(text: &str) -> Result<Contract, String> {
    bound(text.len())?;
    let body = text.strip_suffix('\n').ok_or("missing final newline")?;
    let mut lines = body.split('\n');
    let mut head = Cursor(lines.next().ok_or("empty")?);
    let version = head.field("version ")?;
    head.end()?;
    let mut c = Contract {
        version,
        entities: BTreeMap::new(),
        relations: BTreeMap::new(),
        evidence: BTreeMap::new(),
        assertions: Vec::new(),
    };
    for line in lines {
        let mut cur = Cursor(line);
        if line.starts_with("a ") {
            c.assertions.push(parse_assertion_line(line)?);
            continue;
        } else if line.starts_with("entity ") {
            let id = cur.field("entity ")?;
            let kind = cur.field(" ")?;
            unique(&mut c.entities, id, Entity { kind })?;
        } else if line.starts_with("relation ") {
            let id = cur.field("relation ")?;
            let relation = Relation {
                subject_kind: cur.field(" ")?,
                object_kind: cur.field(" ")?,
            };
            unique(&mut c.relations, id, relation)?;
        } else if line.starts_with("evidence ") {
            let id = cur.field("evidence ")?;
            let sha256 = cur.field(" ")?;
            cur.eat(" ")?;
            let locator = cur.string()?;
            unique(&mut c.evidence, id, Evidence { sha256, locator })?;
        } else {
            return Err("unknown line".into());
        }
        cur.end()?;
    }
    c.validate()?;
    Ok(c)
}
