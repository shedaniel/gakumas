//! A confirmed customization changes an instance, never the shared card library.
use super::*;

#[derive(Clone, Debug, Deserialize, Serialize)]
pub struct InstanceRule {
    pub name: String,
    pub rule: CardRule,
}

/// Validate against this exact input order, before simulating any changes.
pub fn compile_instances(
    deck: &[String],
    custom: &BTreeMap<String, Card>,
    instances: &BTreeMap<usize, InstanceRule>,
) -> Result<BTreeMap<usize, Card>, ProduceError> {
    let mut out = BTreeMap::new();
    for (&index, entry) in instances {
        if deck.get(index) != Some(&entry.name) || custom.contains_key(&entry.name) {
            return Err(ProduceError::InvalidConfig(format!(
                "conflicting or stale customization for {} at index {index}",
                entry.name
            )));
        }
        out.insert(index, entry.rule.to_card(entry.name.clone()));
    }
    Ok(out)
}

impl NormalizedStage {
    /// Candidate decks preserve relative order. Deleting an unrelated earlier
    /// row moves a customized copy. Losing one of several identical titles
    /// cannot be resolved by title alone.
    pub fn resolve_deck(
        &self,
        names: &[String],
        cards: &BTreeMap<String, Card>,
    ) -> Result<Vec<Card>, ProduceError> {
        let mut deck = names
            .iter()
            .map(|name| {
                self.custom_cards
                    .get(name)
                    .or_else(|| cards.get(name))
                    .cloned()
                    .ok_or_else(|| ProduceError::UnknownCards(vec![name.clone()]))
            })
            .collect::<Result<Vec<_>, _>>()?;
        for (&index, card) in &self.custom_instances {
            let name = &card.name;
            if self.deck.get(index) != Some(name) {
                return Err(ProduceError::InvalidConfig(
                    "changed custom deck order".into(),
                ));
            }
            let before = self.deck.iter().filter(|n| *n == name).count();
            let after = names.iter().filter(|n| *n == name).count();
            if after == 0 {
                continue;
            }
            if after < before {
                return Err(ProduceError::InvalidConfig(format!(
                    "ambiguous deletion of {name}"
                )));
            }
            let ordinal = self.deck[..index].iter().filter(|n| *n == name).count();
            let target = names
                .iter()
                .enumerate()
                .filter(|(_, n)| *n == name)
                .nth(ordinal)
                .ok_or_else(|| ProduceError::CardNotInDeck(name.clone()))?
                .0;
            deck[target] = card.clone();
        }
        Ok(deck)
    }
}
