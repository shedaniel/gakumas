//! OCR-independent offer identity. Missing observations never prove a change.
use serde::{Deserialize, Serialize};

#[derive(Clone, Debug, PartialEq, Eq, Serialize, Deserialize)]
pub struct OfferSlot {
    pub slot: u8,
    pub kind: String,
    pub catalog_id: Option<String>,
    pub price: Option<i32>,
    pub enabled: Option<bool>,
}

#[derive(Clone, Debug, PartialEq, Eq, Serialize, Deserialize)]
pub struct OfferKey {
    pub screen: String,
    pub week: Option<u32>,
    pub visit: u32,
    pub slots: Vec<OfferSlot>,
}

#[derive(Clone, Copy, Debug, PartialEq, Eq, Serialize, Deserialize)]
#[serde(rename_all = "snake_case")]
pub enum KeyMatch {
    Same,
    Unknown,
    Changed,
}

fn conflicts<T: Eq>(a: &Option<T>, b: &Option<T>, result: &mut KeyMatch) -> bool {
    match (a, b) {
        (Some(x), Some(y)) => x != y,
        _ => {
            *result = KeyMatch::Unknown;
            false
        }
    }
}

pub fn compare(a: &OfferKey, b: &OfferKey) -> KeyMatch {
    let mut result = KeyMatch::Same;
    if a.screen != b.screen || a.visit != b.visit || conflicts(&a.week, &b.week, &mut result) {
        return KeyMatch::Changed;
    }
    // Detector order and missing rows are not evidence of a replacement.
    for x in &a.slots {
        let Some(y) = b.slots.iter().find(|y| y.slot == x.slot) else {
            result = KeyMatch::Unknown;
            continue;
        };
        if x.kind != y.kind
            || conflicts(&x.catalog_id, &y.catalog_id, &mut result)
            || conflicts(&x.price, &y.price, &mut result)
            || conflicts(&x.enabled, &y.enabled, &mut result)
        {
            return KeyMatch::Changed;
        }
    }
    if b.slots
        .iter()
        .any(|y| !a.slots.iter().any(|x| x.slot == y.slot))
    {
        return KeyMatch::Unknown;
    }
    result
}

#[cfg(test)]
mod tests {
    use super::*;

    fn key() -> OfferKey {
        OfferKey {
            screen: "consult".into(),
            visit: 2,
            week: Some(4),
            slots: vec![OfferSlot {
                slot: 0,
                kind: "card".into(),
                catalog_id: Some("id".into()),
                price: Some(70),
                enabled: Some(true),
            }],
        }
    }

    #[test]
    fn partial_reads_are_symmetric() {
        let a = key();
        assert_eq!(compare(&a, &a), KeyMatch::Same);
        let mut b = key();
        b.slots[0].catalog_id = None;
        for (x, y) in [(&a, &b), (&b, &a), (&b, &b)] {
            assert_eq!(compare(x, y), KeyMatch::Unknown);
        }
        b.slots.clear();
        assert_eq!(compare(&a, &b), KeyMatch::Unknown);
        assert_eq!(compare(&b, &a), KeyMatch::Unknown);
    }

    #[test]
    fn known_conflict_wins_over_missing_fields() {
        let mut b = key();
        b.week = None;
        assert_eq!(compare(&key(), &b), KeyMatch::Unknown);
        b.slots[0].price = Some(71);
        assert_eq!(compare(&key(), &b), KeyMatch::Changed);
        b.slots[0].price = None;
        b.slots[0].enabled = Some(false);
        assert_eq!(compare(&key(), &b), KeyMatch::Changed);
        b.slots[0].enabled = None;
        b.visit += 1;
        assert_eq!(compare(&key(), &b), KeyMatch::Changed);
    }
}
