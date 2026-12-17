//! PyO3 bindings exposing `gk-produce::ocr_norm` and pure `特別指導` OCR-box parsers to Python.

use gk_produce::ocr_norm::{
    IconGlyphOptions, MatchCanonicalOptions, collapse_double_plus, fold_dakuten, fold_jp_ocr,
    is_aligned_icon_glyph, match_canonical, parse_pct_with_icon, strip_icon_glyphs,
};
use gk_produce::training_receipt::{
    extract_training_success_lines, group_preview_rows, tokubetsu_card_title,
    tokubetsu_match_card_title, tokubetsu_option_label,
};
use gk_produce::ElementInput;
use pyo3::exceptions::PyValueError;
use pyo3::prelude::*;
use pyo3::types::PyDict;

fn extract_box_opt(obj: &Bound<'_, PyAny>) -> Option<[f32; 4]> {
    if obj.is_none() {
        return None;
    }
    if let Ok(arr) = obj.extract::<[f32; 4]>() {
        return Some(arr);
    }
    if let Ok(v) = obj.extract::<Vec<f32>>() {
        if v.len() >= 4 {
            return Some([v[0], v[1], v[2], v[3]]);
        }
    }
    None
}

fn py_elem_to_item(obj: &Bound<'_, PyAny>) -> PyResult<ElementInput> {
    if let Ok((text, kind, state, box_xywh, tile_class)) =
        obj.extract::<(String, String, String, Option<[f32; 4]>, String)>()
    {
        return Ok(ElementInput {
            text,
            kind,
            state,
            box_xywh,
            tile_class,
        });
    }
    if let Ok((text, kind, state, box_xywh)) =
        obj.extract::<(String, String, String, Option<[f32; 4]>)>()
    {
        return Ok(ElementInput {
            text,
            kind,
            state,
            box_xywh,
            tile_class: String::new(),
        });
    }
    if let Ok(d) = obj.downcast::<PyDict>() {
        let text = d
            .get_item("text")?
            .and_then(|v| v.extract::<String>().ok())
            .unwrap_or_default();
        let kind = d
            .get_item("kind")?
            .and_then(|v| v.extract::<String>().ok())
            .filter(|s| !s.is_empty())
            .unwrap_or_else(|| "text".to_string());
        let state = d
            .get_item("state")?
            .and_then(|v| v.extract::<String>().ok())
            .unwrap_or_default();
        let box_xywh = d
            .get_item("box")?
            .and_then(|v| extract_box_opt(&v))
            .or_else(|| {
                d.get_item("box_xywh")
                    .ok()
                    .flatten()
                    .and_then(|v| extract_box_opt(&v))
            });
        let tile_class = d
            .get_item("tile_class")?
            .and_then(|v| v.extract::<String>().ok())
            .or_else(|| {
                d.get_item("class")
                    .ok()
                    .flatten()
                    .and_then(|v| v.extract::<String>().ok())
            })
            .unwrap_or_default();
        return Ok(ElementInput {
            text,
            kind,
            state,
            box_xywh,
            tile_class,
        });
    }
    if obj.hasattr("kind")? && obj.hasattr("text")? {
        let kind = obj
            .getattr("kind")?
            .extract::<String>()
            .unwrap_or_else(|_| "text".to_string());
        let text = obj.getattr("text")?.extract::<String>().unwrap_or_default();
        let state = obj
            .getattr("state")
            .ok()
            .and_then(|v| v.extract::<String>().ok())
            .unwrap_or_default();
        let box_xywh = obj
            .getattr("box")
            .ok()
            .and_then(|v| extract_box_opt(&v))
            .or_else(|| {
                obj.getattr("box_xywh")
                    .ok()
                    .and_then(|v| extract_box_opt(&v))
            });
        let tile_class = obj
            .getattr("tile_class")
            .ok()
            .and_then(|v| v.extract::<String>().ok())
            .unwrap_or_default();
        return Ok(ElementInput {
            text,
            kind,
            state,
            box_xywh,
            tile_class,
        });
    }
    Err(PyValueError::new_err(
        "element must be an El object, dict, or (text, kind, state, box[, tile_class]) tuple",
    ))
}

fn py_iter_to_items(obj: &Bound<'_, PyAny>) -> PyResult<Vec<ElementInput>> {
    if obj.hasattr("elements")? {
        let els = obj.getattr("elements")?;
        let mut out = Vec::new();
        for item in els.try_iter()? {
            out.push(py_elem_to_item(&item?)?);
        }
        return Ok(out);
    }
    let mut out = Vec::new();
    for item in obj.try_iter()? {
        out.push(py_elem_to_item(&item?)?);
    }
    Ok(out)
}

#[pyfunction]
#[pyo3(signature = (text, strip_p=true))]
pub(crate) fn rust_strip_icon_glyphs(text: &str, strip_p: bool) -> String {
    strip_icon_glyphs(text, strip_p)
}

#[pyfunction]
pub(crate) fn rust_fold_dakuten(text: &str) -> String {
    fold_dakuten(text)
}

#[pyfunction]
pub(crate) fn rust_collapse_double_plus(text: &str) -> String {
    collapse_double_plus(text)
}

#[pyfunction]
pub(crate) fn rust_fold_jp_ocr(text: &str) -> String {
    fold_jp_ocr(text)
}

#[pyfunction]
#[pyo3(signature = (observed, candidates, min_similarity=0.80, min_margin=0.08, exact_digits=true, preserve_plus=true))]
pub(crate) fn rust_match_canonical(
    observed: &str,
    candidates: Vec<String>,
    min_similarity: f64,
    min_margin: f64,
    exact_digits: bool,
    preserve_plus: bool,
) -> Option<String> {
    let opts = MatchCanonicalOptions {
        min_similarity,
        min_margin,
        exact_digits,
        preserve_plus,
    };
    match_canonical(observed, &candidates, &opts)
}

#[pyfunction]
#[pyo3(signature = (el, peers, min_x=None, max_width=None, max_height=None, exclude=None, allow_after=false, max_gap_ratio=1.2))]
#[allow(clippy::too_many_arguments)]
pub(crate) fn rust_is_aligned_icon_glyph(
    el: &Bound<'_, PyAny>,
    peers: &Bound<'_, PyAny>,
    min_x: Option<f64>,
    max_width: Option<f64>,
    max_height: Option<f64>,
    exclude: Option<&Bound<'_, PyAny>>,
    allow_after: bool,
    max_gap_ratio: f64,
) -> PyResult<bool> {
    let target = py_elem_to_item(el)?;
    let mut peer_items = Vec::new();
    let mut self_idx = None;
    for (idx, item) in peers.try_iter()?.enumerate() {
        let bound = item?;
        if bound.as_ptr() == el.as_ptr() {
            self_idx = Some(idx);
        }
        peer_items.push(py_elem_to_item(&bound)?);
    }
    let exclude_str = match exclude {
        None => "Pp".to_string(),
        Some(obj) => {
            if let Ok(s) = obj.extract::<String>() {
                s
            } else {
                let mut buf = String::new();
                for ch_obj in obj.try_iter()? {
                    let s: String = ch_obj?.extract()?;
                    buf.push_str(&s);
                }
                buf
            }
        }
    };
    let opts = IconGlyphOptions {
        min_x,
        max_width,
        max_height,
        exclude: exclude_str,
        allow_after,
        max_gap_ratio,
    };
    Ok(is_aligned_icon_glyph(&target, &peer_items, self_idx, &opts))
}

#[pyfunction]
pub(crate) fn rust_parse_pct_with_icon(text: &str) -> Option<f64> {
    parse_pct_with_icon(text)
}

#[pyfunction]
pub(crate) fn rust_tokubetsu_option_label(text: &str) -> String {
    tokubetsu_option_label(text)
}

#[pyfunction]
pub(crate) fn rust_tokubetsu_card_title(text: &str) -> Option<String> {
    tokubetsu_card_title(text)
}

#[pyfunction]
pub(crate) fn rust_tokubetsu_match_card_title(
    text: &str,
    candidates: Vec<String>,
) -> Option<String> {
    tokubetsu_match_card_title(text, &candidates)
}

#[pyfunction]
pub(crate) fn rust_group_preview_rows(elements: &Bound<'_, PyAny>) -> PyResult<Vec<Vec<usize>>> {
    let items = py_iter_to_items(elements)?;
    Ok(group_preview_rows(&items))
}

#[pyfunction]
pub(crate) fn rust_extract_training_success_lines(
    elements: &Bound<'_, PyAny>,
) -> PyResult<Vec<String>> {
    let items = py_iter_to_items(elements)?;
    Ok(extract_training_success_lines(&items))
}
