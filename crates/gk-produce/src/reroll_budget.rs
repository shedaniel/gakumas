//! Finite-horizon option value for a scarce, one-use-per-page skill reroll.
//! A sample is the best attainable delta on a whole page (including skip when
//! legal). Pages that follow use this same empirical distribution as a proxy.
#[derive(Debug, PartialEq)]
pub(crate) struct Quote {
    pub expected: f64,
    pub reserve: f64,
    pub margin: f64,
    pub spend: bool,
}

// POLICY[OFFER-03] Price future rolls using the current sample of pages.
pub(crate) fn quote(
    best: f64,
    best_se: f64,
    sample: &[f64],
    budget: u32,
    future_pages: usize,
    se_k: f64,
) -> Option<Quote> {
    if budget == 0 || sample.len() < 2 {
        return None;
    }
    let n = sample.len() as f64;
    let expected = sample.iter().sum::<f64>() / n;
    let variance = sample.iter().map(|x| (x - expected).powi(2)).sum::<f64>() / (n * (n - 1.0));
    let margin = se_k * best_se.hypot(variance.sqrt());
    let b = budget as usize;
    let reserve = if b > future_pages {
        0.0
    } else {
        // V(t,b) counts only value above accepting the initial page. Keep b
        // rerolls, or spend one to gain E[replacement] - value(current page).
        // Iterate backwards in b so both continuation values are from t - 1.
        let mut value = vec![0.0_f64; b + 1];
        for _ in 0..future_pages {
            for i in (1..=b).rev() {
                let hold = value[i];
                let spend = value[i - 1] + expected;
                value[i] = sample.iter().map(|x| hold.max(spend - x)).sum::<f64>() / n;
            }
        }
        (value[b] - value[b - 1]).max(0.0)
    };
    Some(Quote {
        expected,
        reserve,
        margin,
        spend: expected - best > reserve + margin,
    })
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn scarce_roll_is_held_for_future_bad_pages() {
        // Best value 0 or 10 equiprobably. Spending on the first future zero
        // gains 5 with probability 3/4 in two pages. A second roll adds 5/4.
        let decision = |b, t| quote(3.0, 0.0, &[0.0, 10.0], b, t, 0.0).unwrap();
        assert_eq!(decision(1, 2).reserve, 3.75);
        assert!(!decision(1, 2).spend);
        assert_eq!(decision(2, 2).reserve, 1.25);
        assert!(decision(2, 2).spend);
        assert_eq!(decision(3, 2).reserve, 0.0);
        assert!(decision(1, 0).spend);
        assert!(!quote(6.0, 0.0, &[0.0, 10.0], 1, 0, 0.0).unwrap().spend);
    }

    #[test]
    fn ties_uncertainty_and_empty_budget_are_conservative() {
        assert!(quote(-1.0, 0.0, &[0.0, 0.0], 0, 1, 0.5).is_none());
        assert!(quote(-1.0, 0.0, &[0.0], 1, 1, 0.5).is_none());
        assert!(!quote(0.0, 0.0, &[0.0, 0.0], 1, 0, 0.5).unwrap().spend);
        assert!(!quote(-1.0, 4.0, &[0.0, 0.0], 1, 0, 0.5).unwrap().spend);
        assert!(quote(-1.0, 0.0, &[0.0, 0.0], 1, 0, 0.5).unwrap().spend);
        assert!(!quote(4.0, 0.0, &[0.0, 10.0], 1, 0, 0.5).unwrap().spend);
    }
}
