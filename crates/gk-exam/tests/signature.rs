use gk_exam::{new_state_with_pool, step, Action, CardPool, Rng, TurnBuff};
use gk_rules::{load_cards, load_drinks};
use std::{path::PathBuf, sync::Arc};

#[test]
fn kampo_draws_only_tagged_cards_from_deck_or_discard() {
    let dir = PathBuf::from(env!("CARGO_MANIFEST_DIR")).join("../../server/gk/exam/rules");
    let lib = load_cards(&dir).unwrap();
    let drinks = load_drinks(&dir).unwrap();
    let ordinary = &lib["天下無双"];
    assert!(ordinary.unique && !ordinary.tags.contains("idol-unique"));
    let mut rng = Rng::seed_from_u64(0);
    for name in ["無自覚チャーム", "無自覚チャーム+"] {
        let signature = &lib[name];
        assert!(signature.tags.contains("idol-unique"));
        let (pool, ids) = CardPool::build(&[ordinary.clone(), signature.clone()], &lib);
        let pool = Arc::new(pool);
        for zone in ["deck", "discard", "removed", "held"] {
            let mut s =
                new_state_with_pool(pool.clone(), &ids, &[1.; 3], 30, &mut rng, None, false);
            s.hand.clear();
            s.deck = smallvec::smallvec![0];
            match zone {
                "deck" => s.deck.push(1),
                "discard" => s.discard.push(1),
                "removed" => s.removed.push(1),
                "held" => s.held.push(1),
                _ => unreachable!(),
            }
            s.set_drinks(&[drinks["パワフル漢方ドリンク"].clone()]);
            step(&mut s, Action::Drink(0), &mut rng);
            assert_eq!(s.hand.contains(&1), matches!(zone, "deck" | "discard"));
            assert!(!s.hand.contains(&0));
            assert_eq!(s.deck.as_slice(), &[0]);
            assert_eq!(s.tbuff(TurnBuff::HalfCost), 3);
        }
    }
}
