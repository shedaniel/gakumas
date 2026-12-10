use std::collections::BTreeMap;
use std::path::Path;

use gk_exam::{Action, Rng, State, legal_actions, new_state, step};
use gk_rules::{Card, load_cards, load_item_db};
use pyo3::exceptions::PyValueError;
use pyo3::prelude::*;

/// Return the Rust core version string.
#[pyfunction]
fn version() -> &'static str {
    env!("CARGO_PKG_VERSION")
}

/// Load `cards.json` (+ `overrides.json`) and `items.json` from `rules_dir`,
/// returning `(card_count, item_count)`.
#[pyfunction]
fn load_rules_summary(rules_dir: &str) -> PyResult<(usize, usize)> {
    let dir = Path::new(rules_dir);
    let cards = load_cards(dir).map_err(|e| PyValueError::new_err(e.to_string()))?;
    let items = load_item_db(dir).map_err(|e| PyValueError::new_err(e.to_string()))?;
    Ok((cards.len(), items.len()))
}

/// Thin Python wrapper around a loaded card library (`name -> Card`).
#[pyclass]
struct PyLibrary {
    cards: BTreeMap<String, Card>,
}

#[pymethods]
impl PyLibrary {
    #[staticmethod]
    fn from_dir(rules_dir: &str) -> PyResult<Self> {
        let cards = load_cards(rules_dir).map_err(|e| PyValueError::new_err(e.to_string()))?;
        Ok(Self { cards })
    }

    fn __len__(&self) -> usize {
        self.cards.len()
    }

    fn has_card(&self, name: &str) -> bool {
        self.cards.contains_key(name)
    }
}

/// Thin Python wrapper around `gk_exam::State` and a deterministic `Rng`.
#[pyclass]
struct PyExam {
    state: State,
    rng: Rng,
}

#[pymethods]
impl PyExam {
    #[new]
    #[pyo3(signature = (lib, deck_names, turns, stamina, seed=0))]
    fn new(
        lib: &PyLibrary,
        deck_names: Vec<String>,
        turns: Vec<f64>,
        stamina: i32,
        seed: u64,
    ) -> PyResult<Self> {
        let mut deck = Vec::with_capacity(deck_names.len());
        for name in &deck_names {
            let card = lib
                .cards
                .get(name)
                .ok_or_else(|| PyValueError::new_err(format!("unknown card: {name}")))?;
            deck.push(card.clone());
        }
        let mut rng = Rng::seed_from_u64(seed);
        let state = new_state(&deck, &turns, stamina, &mut rng, None, Some(&lib.cards), true);
        Ok(Self { state, rng })
    }

    #[getter]
    fn score(&self) -> i64 {
        self.state.score
    }

    #[getter]
    fn stamina(&self) -> i32 {
        self.state.stamina
    }

    #[getter]
    fn genki(&self) -> i32 {
        self.state.genki
    }

    #[getter]
    fn turn(&self) -> usize {
        self.state.turn
    }

    #[getter]
    fn done(&self) -> bool {
        self.state.done
    }

    fn legal_actions(&self) -> Vec<i32> {
        legal_actions(&self.state)
            .into_iter()
            .map(Action::to_i32)
            .collect()
    }

    fn step(&mut self, action: i32) {
        step(&mut self.state, Action::from_i32(action), &mut self.rng);
    }

    fn clone_exam(&self, seed: Option<u64>) -> Self {
        Self {
            state: self.state.clone(),
            rng: seed.map(Rng::seed_from_u64).unwrap_or(self.rng),
        }
    }

    fn summary(&self) -> String {
        self.state.summary()
    }
}

#[pymodule]
fn gk_py(m: &Bound<'_, PyModule>) -> PyResult<()> {
    m.add_function(wrap_pyfunction!(version, m)?)?;
    m.add_function(wrap_pyfunction!(load_rules_summary, m)?)?;
    m.add_class::<PyLibrary>()?;
    m.add_class::<PyExam>()?;
    Ok(())
}
