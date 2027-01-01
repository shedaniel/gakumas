//! Unified Japanese OCR normalization, icon-glyph stripping, and bounded canonical matching
//! (`gk-produce::ocr_norm`).
//!
//! Zero Python dependencies and zero external regex/Unicode crates — portable across the
//! desktop PyO3 bridge (`gk-py`) and future untethered Android companions (JNI / UniFFI).
//!
//! Never use fuzzy matching ([`match_canonical`]) for payment totals, balances, or danger dialogs.

use std::collections::HashSet;

use crate::guard::ElementInput;
use gk_produce::master::sequence_matcher_ratio;

/// Unicode General Category `Sc` (Currency Symbol) and `So` (Other Symbol) inclusive ranges,
/// matching `unicodedata.category(ch) in ("Sc", "So")`.
const SC_SO_RANGES: &[(u32, u32)] = &[
    (0x0024, 0x0024), (0x00A2, 0x00A6), (0x00A9, 0x00A9), (0x00AE, 0x00AE), (0x00B0, 0x00B0), (0x0482, 0x0482), (0x058D, 0x058F), (0x060B, 0x060B),
    (0x060E, 0x060F), (0x06DE, 0x06DE), (0x06E9, 0x06E9), (0x06FD, 0x06FE), (0x07F6, 0x07F6), (0x07FE, 0x07FF), (0x09F2, 0x09F3), (0x09FA, 0x09FB),
    (0x0AF1, 0x0AF1), (0x0B70, 0x0B70), (0x0BF3, 0x0BFA), (0x0C7F, 0x0C7F), (0x0D4F, 0x0D4F), (0x0D79, 0x0D79), (0x0E3F, 0x0E3F), (0x0F01, 0x0F03),
    (0x0F13, 0x0F13), (0x0F15, 0x0F17), (0x0F1A, 0x0F1F), (0x0F34, 0x0F34), (0x0F36, 0x0F36), (0x0F38, 0x0F38), (0x0FBE, 0x0FC5), (0x0FC7, 0x0FCC),
    (0x0FCE, 0x0FCF), (0x0FD5, 0x0FD8), (0x109E, 0x109F), (0x1390, 0x1399), (0x166D, 0x166D), (0x17DB, 0x17DB), (0x1940, 0x1940), (0x19DE, 0x19FF),
    (0x1B61, 0x1B6A), (0x1B74, 0x1B7C), (0x20A0, 0x20C0), (0x2100, 0x2101), (0x2103, 0x2106), (0x2108, 0x2109), (0x2114, 0x2114), (0x2116, 0x2117),
    (0x211E, 0x2123), (0x2125, 0x2125), (0x2127, 0x2127), (0x2129, 0x2129), (0x212E, 0x212E), (0x213A, 0x213B), (0x214A, 0x214A), (0x214C, 0x214D),
    (0x214F, 0x214F), (0x218A, 0x218B), (0x2195, 0x2199), (0x219C, 0x219F), (0x21A1, 0x21A2), (0x21A4, 0x21A5), (0x21A7, 0x21AD), (0x21AF, 0x21CD),
    (0x21D0, 0x21D1), (0x21D3, 0x21D3), (0x21D5, 0x21F3), (0x2300, 0x2307), (0x230C, 0x231F), (0x2322, 0x2328), (0x232B, 0x237B), (0x237D, 0x239A),
    (0x23B4, 0x23DB), (0x23E2, 0x2429), (0x2440, 0x244A), (0x249C, 0x24E9), (0x2500, 0x25B6), (0x25B8, 0x25C0), (0x25C2, 0x25F7), (0x2600, 0x266E),
    (0x2670, 0x2767), (0x2794, 0x27BF), (0x2800, 0x28FF), (0x2B00, 0x2B2F), (0x2B45, 0x2B46), (0x2B4D, 0x2B73), (0x2B76, 0x2B95), (0x2B97, 0x2BFF),
    (0x2CE5, 0x2CEA), (0x2E50, 0x2E51), (0x2E80, 0x2E99), (0x2E9B, 0x2EF3), (0x2F00, 0x2FD5), (0x2FF0, 0x2FFF), (0x3004, 0x3004), (0x3012, 0x3013),
    (0x3020, 0x3020), (0x3036, 0x3037), (0x303E, 0x303F), (0x3190, 0x3191), (0x3196, 0x319F), (0x31C0, 0x31E5), (0x31EF, 0x31EF), (0x3200, 0x321E),
    (0x322A, 0x3247), (0x3250, 0x3250), (0x3260, 0x327F), (0x328A, 0x32B0), (0x32C0, 0x33FF), (0x4DC0, 0x4DFF), (0xA490, 0xA4C6), (0xA828, 0xA82B),
    (0xA836, 0xA839), (0xAA77, 0xAA79), (0xFD40, 0xFD4F), (0xFDCF, 0xFDCF), (0xFDFC, 0xFDFF), (0xFE69, 0xFE69), (0xFF04, 0xFF04), (0xFFE0, 0xFFE1),
    (0xFFE4, 0xFFE6), (0xFFE8, 0xFFE8), (0xFFED, 0xFFEE), (0xFFFC, 0xFFFD), (0x10137, 0x1013F), (0x10179, 0x10189), (0x1018C, 0x1018E), (0x10190, 0x1019C),
    (0x101A0, 0x101A0), (0x101D0, 0x101FC), (0x10877, 0x10878), (0x10AC8, 0x10AC8), (0x1173F, 0x1173F), (0x11FD5, 0x11FF1), (0x16B3C, 0x16B3F), (0x16B45, 0x16B45),
    (0x1BC9C, 0x1BC9C), (0x1CC00, 0x1CCEF), (0x1CD00, 0x1CEB3), (0x1CF50, 0x1CFC3), (0x1D000, 0x1D0F5), (0x1D100, 0x1D126), (0x1D129, 0x1D164), (0x1D16A, 0x1D16C),
    (0x1D183, 0x1D184), (0x1D18C, 0x1D1A9), (0x1D1AE, 0x1D1EA), (0x1D200, 0x1D241), (0x1D245, 0x1D245), (0x1D300, 0x1D356), (0x1D800, 0x1D9FF), (0x1DA37, 0x1DA3A),
    (0x1DA6D, 0x1DA74), (0x1DA76, 0x1DA83), (0x1DA85, 0x1DA86), (0x1E14F, 0x1E14F), (0x1E2FF, 0x1E2FF), (0x1ECAC, 0x1ECAC), (0x1ECB0, 0x1ECB0), (0x1ED2E, 0x1ED2E),
    (0x1F000, 0x1F02B), (0x1F030, 0x1F093), (0x1F0A0, 0x1F0AE), (0x1F0B1, 0x1F0BF), (0x1F0C1, 0x1F0CF), (0x1F0D1, 0x1F0F5), (0x1F10D, 0x1F1AD), (0x1F1E6, 0x1F202),
    (0x1F210, 0x1F23B), (0x1F240, 0x1F248), (0x1F250, 0x1F251), (0x1F260, 0x1F265), (0x1F300, 0x1F3FA), (0x1F400, 0x1F6D7), (0x1F6DC, 0x1F6EC), (0x1F6F0, 0x1F6FC),
    (0x1F700, 0x1F776), (0x1F77B, 0x1F7D9), (0x1F7E0, 0x1F7EB), (0x1F7F0, 0x1F7F0), (0x1F800, 0x1F80B), (0x1F810, 0x1F847), (0x1F850, 0x1F859), (0x1F860, 0x1F887),
    (0x1F890, 0x1F8AD), (0x1F8B0, 0x1F8BB), (0x1F8C0, 0x1F8C1), (0x1F900, 0x1FA53), (0x1FA60, 0x1FA6D), (0x1FA70, 0x1FA7C), (0x1FA80, 0x1FA89), (0x1FA8F, 0x1FAC6),
    (0x1FACE, 0x1FADC), (0x1FADF, 0x1FAE9), (0x1FAF0, 0x1FAF8), (0x1FB00, 0x1FB92), (0x1FB94, 0x1FBEF),
];

/// Options controlling [`match_canonical`].
#[derive(Debug, Clone, Copy, PartialEq)]
pub struct MatchCanonicalOptions {
    pub min_similarity: f64,
    pub min_margin: f64,
    pub exact_digits: bool,
    pub preserve_plus: bool,
}

impl Default for MatchCanonicalOptions {
    fn default() -> Self {
        Self {
            min_similarity: 0.80,
            min_margin: 0.08,
            exact_digits: true,
            preserve_plus: true,
        }
    }
}

/// Full-precision `f64` OCR element box for geometry-sensitive checks such as
/// [`is_aligned_icon_glyph_f64`].
#[derive(Debug, Clone, PartialEq)]
pub struct OcrBox<'a> {
    pub kind: &'a str,
    pub state: &'a str,
    pub text: &'a str,
    pub box_xywh: [f64; 4],
}

impl<'a> OcrBox<'a> {
    pub fn centre(&self) -> [f64; 2] {
        let [x, y, w, h] = self.box_xywh;
        [x + w / 2.0, y + h / 2.0]
    }
}

/// Options controlling [`is_aligned_icon_glyph`] and [`is_aligned_icon_glyph_f64`].
#[derive(Debug, Clone, PartialEq)]
pub struct IconGlyphOptions {
    pub min_x: Option<f64>,
    pub max_width: Option<f64>,
    pub max_height: Option<f64>,
    pub exclude: Vec<String>,
    pub allow_after: bool,
    pub max_gap_ratio: f64,
}

impl Default for IconGlyphOptions {
    fn default() -> Self {
        Self {
            min_x: None,
            max_width: None,
            max_height: None,
            exclude: vec!["P".to_string(), "p".to_string()],
            allow_after: false,
            max_gap_ratio: 1.2,
        }
    }
}

fn is_sc_or_so(c: char) -> bool {
    let cp = c as u32;
    SC_SO_RANGES
        .binary_search_by(|&(lo, hi)| {
            if cp < lo {
                std::cmp::Ordering::Greater
            } else if cp > hi {
                std::cmp::Ordering::Less
            } else {
                std::cmp::Ordering::Equal
            }
        })
        .is_ok()
}

fn is_explicit_icon_glyph(c: char) -> bool {
    matches!(c, '?' | '℗' | '©' | '®' | '$' | '¥' | '☃' | '○' | '●' | '◎')
}

fn is_preserved_symbol(c: char) -> bool {
    matches!(c, '♪' | '♡')
}

pub(crate) fn is_jp_char(c: char) -> bool {
    ('\u{3040}'..='\u{30FF}').contains(&c) || ('\u{4E00}'..='\u{9FFF}').contains(&c)
}

fn is_non_pictogram_char(c: char) -> bool {
    c.is_ascii_alphanumeric()
        || matches!(c, '+' | '-' | '−' | '%')
        || ('\u{3040}'..='\u{309F}').contains(&c)
        || ('\u{30A0}'..='\u{30FF}').contains(&c)
        || ('\u{4E00}'..='\u{9FFF}').contains(&c)
}

/// Canonical Chinese/variant kanji OCR fixes (all 16 entries, matching Python `gk.agent.scene.OCR_FIXES`).
pub(crate) fn fix_ocr_char(c: char) -> char {
    match c {
        '费' => '費',
        '爱' => '愛',
        '联' => '取',
        '值' => '値',
        '增' => '増',
        '强' => '強',
        '气' => '気',
        '择' => '択',
        '续' => '続',
        '选' => '選',
        '动' => '動',
        '复' => '複',
        '别' => '別',
        '絕' => '絶',
        '黑' => '黒',
        '换' => '換',
        _ => c,
    }
}

fn is_katakana(c: char) -> bool {
    ('\u{30A0}'..='\u{30FF}').contains(&c)
}

fn halfwidth_kana_to_full(c: char) -> Option<char> {
    let out = match c {
        '\u{FF61}' => '。',
        '\u{FF62}' => '「',
        '\u{FF63}' => '」',
        '\u{FF64}' => '、',
        '\u{FF65}' => '・',
        '\u{FF66}' => 'ヲ',
        '\u{FF67}' => 'ァ',
        '\u{FF68}' => 'ィ',
        '\u{FF69}' => 'ゥ',
        '\u{FF6A}' => 'ェ',
        '\u{FF6B}' => 'ォ',
        '\u{FF6C}' => 'ャ',
        '\u{FF6D}' => 'ュ',
        '\u{FF6E}' => 'ョ',
        '\u{FF6F}' => 'ッ',
        '\u{FF70}' => 'ー',
        '\u{FF71}' => 'ア',
        '\u{FF72}' => 'イ',
        '\u{FF73}' => 'ウ',
        '\u{FF74}' => 'エ',
        '\u{FF75}' => 'オ',
        '\u{FF76}' => 'カ',
        '\u{FF77}' => 'キ',
        '\u{FF78}' => 'ク',
        '\u{FF79}' => 'ケ',
        '\u{FF7A}' => 'コ',
        '\u{FF7B}' => 'サ',
        '\u{FF7C}' => 'シ',
        '\u{FF7D}' => 'ス',
        '\u{FF7E}' => 'セ',
        '\u{FF7F}' => 'ソ',
        '\u{FF80}' => 'タ',
        '\u{FF81}' => 'チ',
        '\u{FF82}' => 'ツ',
        '\u{FF83}' => 'テ',
        '\u{FF84}' => 'ト',
        '\u{FF85}' => 'ナ',
        '\u{FF86}' => 'ニ',
        '\u{FF87}' => 'ヌ',
        '\u{FF88}' => 'ネ',
        '\u{FF89}' => 'ノ',
        '\u{FF8A}' => 'ハ',
        '\u{FF8B}' => 'ヒ',
        '\u{FF8C}' => 'フ',
        '\u{FF8D}' => 'ヘ',
        '\u{FF8E}' => 'ホ',
        '\u{FF8F}' => 'マ',
        '\u{FF90}' => 'ミ',
        '\u{FF91}' => 'ム',
        '\u{FF92}' => 'メ',
        '\u{FF93}' => 'モ',
        '\u{FF94}' => 'ヤ',
        '\u{FF95}' => 'ユ',
        '\u{FF96}' => 'ヨ',
        '\u{FF97}' => 'ラ',
        '\u{FF98}' => 'リ',
        '\u{FF99}' => 'ル',
        '\u{FF9A}' => 'レ',
        '\u{FF9B}' => 'ロ',
        '\u{FF9C}' => 'ワ',
        '\u{FF9D}' => 'ン',
        _ => return None,
    };
    Some(out)
}

fn compose_dakuten(base: char) -> Option<char> {
    let out = match base {
        'カ' => 'ガ',
        'キ' => 'ギ',
        'ク' => 'グ',
        'ケ' => 'ゲ',
        'コ' => 'ゴ',
        'サ' => 'ザ',
        'シ' => 'ジ',
        'ス' => 'ズ',
        'セ' => 'ゼ',
        'ソ' => 'ゾ',
        'タ' => 'ダ',
        'チ' => 'ヂ',
        'ツ' => 'ヅ',
        'テ' => 'デ',
        'ト' => 'ド',
        'ハ' => 'バ',
        'ヒ' => 'ビ',
        'フ' => 'ブ',
        'ヘ' => 'ベ',
        'ホ' => 'ボ',
        'ウ' => 'ヴ',
        'ワ' => 'ヷ',
        'ヰ' => 'ヸ',
        'ヱ' => 'ヹ',
        'ヲ' => 'ヺ',
        'ヽ' => 'ヾ',
        'か' => 'が',
        'き' => 'ぎ',
        'く' => 'ぐ',
        'け' => 'げ',
        'こ' => 'ご',
        'さ' => 'ざ',
        'し' => 'じ',
        'す' => 'ず',
        'せ' => 'ぜ',
        'そ' => 'ぞ',
        'た' => 'だ',
        'ち' => 'ぢ',
        'つ' => 'づ',
        'て' => 'で',
        'と' => 'ど',
        'は' => 'ば',
        'ひ' => 'び',
        'ふ' => 'ぶ',
        'へ' => 'べ',
        'ほ' => 'ぼ',
        'う' => 'ゔ',
        'ゝ' => 'ゞ',
        _ => return None,
    };
    Some(out)
}

fn compose_handakuten(base: char) -> Option<char> {
    let out = match base {
        'ハ' => 'パ',
        'ヒ' => 'ピ',
        'フ' => 'プ',
        'ヘ' => 'ペ',
        'ホ' => 'ポ',
        'は' => 'ぱ',
        'ひ' => 'ぴ',
        'ふ' => 'ぷ',
        'へ' => 'ぺ',
        'ほ' => 'ぽ',
        _ => return None,
    };
    Some(out)
}

/// Options controlling [`normalize_text`], the single shared NFKC + OCR normalizer
/// used across `ocr_norm`, `guard`, and `screen`.
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub struct TextNormOptions {
    /// Apply the canonical 15-char Chinese/variant kanji OCR fix table (`fix_ocr_char`).
    pub apply_ocr_fixes: bool,
    /// Convert `夕` adjacent to Katakana (`\u{30A0}..=\u{30FF}`) to `タ` (matching `scene.fix_ocr`).
    pub apply_kata_ta: bool,
    /// Fold half-width katakana (`\u{FF61}..=\u{FF9D}`), voiced marks (`\u{FF9E}`/`\u{3099}`,
    /// `\u{FF9F}`/`\u{309A}`), and full-width currency/punctuation (`\u{FFE0}..=\u{FFE6}`).
    pub fold_kana_and_currency: bool,
    /// Fold extended NFKC symbols: circled Latin/digits (`Ⓐ..Ⓩ`, `⓪..⑳`), Roman numerals
    /// (`Ⅰ..Ⅹ`), dots/ellipsis/double-punct/degree (`…`, `‼`, `℃`), standalone voiced marks
    /// (`゛`/`゜`), kana digraphs (`ゟ`, `ヿ`), extra Unicode spaces, and `\u{FFE3}` -> `" \u{0304}"`.
    pub fold_extended_nfkc: bool,
    /// Strip ASCII spaces (`' '`) after normalization.
    pub strip_spaces: bool,
    /// Trim leading and trailing whitespace when `strip_spaces` is `false`.
    pub trim_spaces: bool,
}

impl TextNormOptions {
    /// Full NFKC + `fix_ocr_char`, preserving whitespace (for `strip_icon_glyphs`).
    pub const OCR_PRESERVE_SPACES: Self = Self {
        apply_ocr_fixes: true,
        apply_kata_ta: false,
        fold_kana_and_currency: true,
        fold_extended_nfkc: true,
        strip_spaces: false,
        trim_spaces: false,
    };

    /// Full NFKC + `fix_ocr_char`, stripping ASCII spaces (for `norm_ocr` / `fold_jp_ocr`).
    pub const OCR_STRIP_SPACES: Self = Self {
        strip_spaces: true,
        ..Self::OCR_PRESERVE_SPACES
    };

    /// Guard/produce clean normalization (`fix_ocr_char` + `KATA_TA` + width/kana NFKC, strip spaces).
    pub const GUARD_STRIP_SPACES: Self = Self {
        apply_ocr_fixes: true,
        apply_kata_ta: true,
        fold_kana_and_currency: true,
        fold_extended_nfkc: false,
        strip_spaces: true,
        trim_spaces: false,
    };

    /// Guard normalization preserving ASCII spaces (for price-label matching).
    pub const GUARD_PRESERVE_SPACES: Self = Self {
        strip_spaces: false,
        ..Self::GUARD_STRIP_SPACES
    };

    /// Scene normalization (`fix_ocr_char` + width/kana NFKC, strip spaces, no `KATA_TA`).
    pub const SCENE_STRIP_SPACES: Self = Self {
        apply_kata_ta: false,
        ..Self::GUARD_STRIP_SPACES
    };

    /// Lightweight width/yen NFKC preserving interior whitespace and trimming ends (for HUD/price pills).
    pub const NFKC_PRESERVE_SPACES: Self = Self {
        apply_ocr_fixes: false,
        apply_kata_ta: false,
        fold_kana_and_currency: false,
        fold_extended_nfkc: false,
        strip_spaces: false,
        trim_spaces: true,
    };
}

/// Unified NFKC width/kana/symbol + OCR kanji normalizer parameterized by [`TextNormOptions`].
pub fn normalize_text(text: &str, opts: &TextNormOptions) -> String {
    if text.is_empty() {
        return String::new();
    }
    let mut out = String::with_capacity(text.len());
    let mut prev_raw: Option<char> = None;
    let mut iter = text.chars().peekable();
    while let Some(raw_c) = iter.next() {
        let c = if opts.apply_kata_ta && raw_c == '夕' {
            let prev_kata = prev_raw.is_some_and(is_katakana);
            let next_kata = iter.peek().copied().is_some_and(is_katakana);
            if prev_kata || next_kata { 'タ' } else { raw_c }
        } else {
            raw_c
        };
        prev_raw = Some(raw_c);

        match c {
            // Fullwidth ASCII (`！`..`～`) -> ASCII (`!`..`~`)
            '\u{FF01}'..='\u{FF5E}' => {
                out.push(char::from_u32((c as u32) - 0xFEE0).unwrap_or(c));
            }
            // Core spaces normalized to ASCII space under NFKC
            ' ' | '\u{00A0}' | '\u{3000}' => {
                if !opts.strip_spaces {
                    out.push(' ');
                }
            }
            // Extra Unicode spaces under full NFKC
            '\u{2000}'..='\u{200A}' | '\u{202F}' | '\u{205F}' if opts.fold_extended_nfkc => {
                if !opts.strip_spaces {
                    out.push(' ');
                }
            }
            // Fullwidth Yen sign (always folded, including `NFKC_PRESERVE_SPACES`)
            '\u{FFE5}' => out.push('¥'),
            // Fullwidth currency & symbols
            '\u{FFE0}' if opts.fold_kana_and_currency => out.push('¢'),
            '\u{FFE1}' if opts.fold_kana_and_currency => out.push('£'),
            '\u{FFE2}' if opts.fold_kana_and_currency => out.push('¬'),
            '\u{FFE3}' if opts.fold_kana_and_currency => {
                if opts.fold_extended_nfkc {
                    if !opts.strip_spaces {
                        out.push(' ');
                    }
                    out.push('\u{0304}');
                } else {
                    out.push('¯');
                }
            }
            '\u{FFE4}' if opts.fold_kana_and_currency => out.push('¦'),
            '\u{FFE6}' if opts.fold_kana_and_currency => out.push('₩'),
            // Circled Latin letters (`Ⓐ`..`Ⓩ`, `ⓐ`..`ⓩ`) -> ASCII (`A`..`Z`, `a`..`z`), e.g. `Ⓟ` -> `P`
            '\u{24B6}'..='\u{24CF}' if opts.fold_extended_nfkc => {
                out.push(char::from_u32((c as u32) - 0x24B6 + ('A' as u32)).unwrap_or(c));
            }
            '\u{24D0}'..='\u{24E9}' if opts.fold_extended_nfkc => {
                out.push(char::from_u32((c as u32) - 0x24D0 + ('a' as u32)).unwrap_or(c));
            }
            // Circled digits (`⓪`, `①`..`⑳`)
            '\u{24EA}' if opts.fold_extended_nfkc => out.push('0'),
            '\u{2460}'..='\u{2468}' if opts.fold_extended_nfkc => {
                out.push(char::from_u32((c as u32) - 0x2460 + ('1' as u32)).unwrap_or(c));
            }
            '\u{2469}'..='\u{2473}' if opts.fold_extended_nfkc => {
                let n = (c as u32) - 0x2469 + 10;
                out.push_str(&n.to_string());
            }
            // Roman numerals (`Ⅰ`..`Ⅹ`)
            '\u{2160}' if opts.fold_extended_nfkc => out.push('I'),
            '\u{2161}' if opts.fold_extended_nfkc => out.push_str("II"),
            '\u{2162}' if opts.fold_extended_nfkc => out.push_str("III"),
            '\u{2163}' if opts.fold_extended_nfkc => out.push_str("IV"),
            '\u{2164}' if opts.fold_extended_nfkc => out.push('V'),
            '\u{2165}' if opts.fold_extended_nfkc => out.push_str("VI"),
            '\u{2166}' if opts.fold_extended_nfkc => out.push_str("VII"),
            '\u{2167}' if opts.fold_extended_nfkc => out.push_str("VIII"),
            '\u{2168}' if opts.fold_extended_nfkc => out.push_str("IX"),
            '\u{2169}' if opts.fold_extended_nfkc => out.push('X'),
            // Dots, ellipsis, double punctuation, and degree symbols under NFKC
            '\u{2024}' if opts.fold_extended_nfkc => out.push('.'),
            '\u{2025}' if opts.fold_extended_nfkc => out.push_str(".."),
            '\u{2026}' if opts.fold_extended_nfkc => out.push_str("..."),
            '\u{203C}' if opts.fold_extended_nfkc => out.push_str("!!"),
            '\u{2047}' if opts.fold_extended_nfkc => out.push_str("??"),
            '\u{2048}' if opts.fold_extended_nfkc => out.push_str("?!"),
            '\u{2049}' if opts.fold_extended_nfkc => out.push_str("!?"),
            '\u{2103}' if opts.fold_extended_nfkc => out.push_str("°C"),
            '\u{2109}' if opts.fold_extended_nfkc => out.push_str("°F"),
            // Standalone katakana-hiragana voiced/semi-voiced marks under NFKC
            '\u{309B}' if opts.fold_extended_nfkc => {
                if !opts.strip_spaces {
                    out.push(' ');
                }
                out.push('\u{3099}');
            }
            '\u{309C}' if opts.fold_extended_nfkc => {
                if !opts.strip_spaces {
                    out.push(' ');
                }
                out.push('\u{309A}');
            }
            // Half-width / combining dakuten
            '\u{FF9E}' | '\u{3099}' if opts.fold_kana_and_currency => {
                if let Some(prev) = out.chars().next_back() {
                    if let Some(comp) = compose_dakuten(prev) {
                        out.pop();
                        out.push(comp);
                        continue;
                    }
                }
                out.push(if opts.fold_extended_nfkc { '\u{3099}' } else { '゛' });
            }
            // Half-width / combining handakuten
            '\u{FF9F}' | '\u{309A}' if opts.fold_kana_and_currency => {
                if let Some(prev) = out.chars().next_back() {
                    if let Some(comp) = compose_handakuten(prev) {
                        out.pop();
                        out.push(comp);
                        continue;
                    }
                }
                out.push(if opts.fold_extended_nfkc { '\u{309A}' } else { '゜' });
            }
            // Kana digraphs under NFKC
            '\u{309F}' if opts.fold_extended_nfkc => out.push_str("より"),
            '\u{30FF}' if opts.fold_extended_nfkc => out.push_str("コト"),
            _ => {
                if opts.fold_kana_and_currency {
                    if let Some(fk) = halfwidth_kana_to_full(c) {
                        out.push(fk);
                        continue;
                    }
                }
                out.push(if opts.apply_ocr_fixes {
                    fix_ocr_char(c)
                } else {
                    c
                });
            }
        }
    }
    if opts.trim_spaces && !opts.strip_spaces {
        out.trim().to_string()
    } else {
        out
    }
}

/// Normalize OCR text matching Python `gk.agent.scene.norm(text)`:
/// NFKC + `OCR_FIXES` + strip ASCII spaces.
pub(crate) fn norm_ocr(text: &str) -> String {
    normalize_text(text, &TextNormOptions::OCR_STRIP_SPACES)
}

/// Whole control labels only. Never strip arbitrary prefixes from prose or prices.
pub(crate) fn dialogue_control(label: &str) -> &str {
    if label.eq_ignore_ascii_case("DSKIP") || label.eq_ignore_ascii_case("SKIP") {
        "SKIP"
    } else if matches!(label, "以早送り" | "Ⅷ早送り" | "ゆ早送り" | "D早送り") {
        "早送り"
    } else {
        label
    }
}

/// Recover only the lesson glyphs after an intact stat and before an intact スン.
/// A selected tile must independently corroborate any noisy read.
pub(crate) fn lesson_stat(label: &str) -> Option<&str> {
    let stat = label.get(..2)?;
    if !matches!(stat, "Vo" | "Da" | "Vi") {
        return None;
    }
    let suffix = label[2..].strip_prefix('.').unwrap_or(&label[2..]);
    let glyphs = suffix.strip_suffix("スン")?;
    let mut chars = glyphs.chars();
    if !matches!(chars.next()?, 'レ' | 'l' | 'L' | '!' | 'y') {
        return None;
    }
    matches!(chars.as_str(), "" | "ッ" | "ツ" | "y" | "·ツ" | "·y").then_some(stat)
}

/// Strip isolated runs of `'P'` (`(?<![A-Za-z])P+(?![A-Za-z])`).
fn strip_isolated_p(s: &str) -> String {
    let chars: Vec<char> = s.chars().collect();
    let mut out = String::with_capacity(s.len());
    let mut i = 0;
    while i < chars.len() {
        if chars[i] == 'P' {
            let start = i;
            while i < chars.len() && chars[i] == 'P' {
                i += 1;
            }
            let prev_alpha = start > 0 && chars[start - 1].is_ascii_alphabetic();
            let next_alpha = i < chars.len() && chars[i].is_ascii_alphabetic();
            if prev_alpha || next_alpha {
                for &c in &chars[start..i] {
                    out.push(c);
                }
            }
        } else {
            out.push(chars[i]);
            i += 1;
        }
    }
    out
}

/// Strip P-coin, currency, stat-badge, and pictogram OCR artifacts while keeping semantic text.
///
/// Mirrors `server/gk/agent/ocr_norm.py:strip_icon_glyphs`.
pub fn strip_icon_glyphs(text: &str, strip_p: bool) -> String {
    let normalized = normalize_text(text, &TextNormOptions::OCR_PRESERVE_SPACES);
    let filtered: String = normalized
        .chars()
        .filter(|&ch| {
            !is_explicit_icon_glyph(ch) && !(is_sc_or_so(ch) && !is_preserved_symbol(ch))
        })
        .collect();
    let after_p = if strip_p {
        strip_isolated_p(&filtered)
    } else {
        filtered
    };
    after_p.chars().filter(|c| !c.is_whitespace()).collect()
}

pub(crate) fn is_cjk_ideograph(c: char) -> bool {
    ('\u{4E00}'..='\u{9FFF}').contains(&c)
}

/// Strip at most one leading OCR icon/arrow/box glyph (e.g. `ニ`, `二`, `区`, `図`, `回`, `口`,
/// `く`, `レ`, or a non-alphanumeric non-CJK symbol such as `⇄` / `+`) immediately preceding
/// `verb` (e.g. `"ニチェンジ"` -> `"チェンジ"`, `"図強化"` -> `"強化"`).
///
/// Returns `text` unchanged if `text` does not equal `verb` or `<single-icon-glyph><verb>`.
pub fn strip_picker_icon_prefix<'a>(text: &'a str, verb: &'a str) -> &'a str {
    if text == verb {
        return text;
    }
    if let Some(prefix) = text.strip_suffix(verb) {
        let mut chars = prefix.chars();
        if let (Some(first), None) = (chars.next(), chars.next()) {
            if matches!(first, '区' | '図' | '回' | '口' | 'く' | 'レ' | '二' | 'ニ')
                || (!first.is_alphanumeric() && !is_cjk_ideograph(first))
            {
                return verb;
            }
        }
    }
    text
}

/// Returns `true` if `text` contains a UI selection/picker cue (`選択`, `選択する`, `選択中`,
/// `選択肢`, `選択してください`, `選択した...`, `選択します`, `...選択`) rather than a battle
/// card-tutor effect clause (`...を選択し、...`, e.g. `山札か捨札にあるスキルカードを選択し、手札に移動`).
pub fn contains_ui_select_cue(text: &str) -> bool {
    let clean = normalize_text(text, &TextNormOptions::GUARD_STRIP_SPACES);
    let mut start = 0;
    while let Some(pos) = clean[start..].find("選択") {
        let after = start + pos + "選択".len();
        let rest = &clean[after..];
        let is_effect_clause = rest.starts_with('し')
            && !rest.starts_with("して")
            && !rest.starts_with("した")
            && !rest.starts_with("しま");
        if !is_effect_clause {
            return true;
        }
        start = after;
    }
    false
}

/// Fold Japanese dakuten/handakuten combining marks (e.g. `プ`/`ブ` -> `フ`) while preserving `+`.
///
/// Mirrors `server/gk/agent/ocr_norm.py:fold_dakuten` over all of `U+3040..=U+30FF`.
pub fn fold_dakuten(text: &str) -> String {
    let mut out = String::with_capacity(text.len());
    for ch in text.chars() {
        match ch {
            // Hiragana dakuten / handakuten
            'が' => out.push('か'),
            'ぎ' => out.push('き'),
            'ぐ' => out.push('く'),
            'げ' => out.push('け'),
            'ご' => out.push('こ'),
            'ざ' => out.push('さ'),
            'じ' => out.push('し'),
            'ず' => out.push('す'),
            'ぜ' => out.push('せ'),
            'ぞ' => out.push('そ'),
            'だ' => out.push('た'),
            'ぢ' => out.push('ち'),
            'づ' => out.push('つ'),
            'で' => out.push('て'),
            'ど' => out.push('と'),
            'ば' | 'ぱ' => out.push('は'),
            'び' | 'ぴ' => out.push('ひ'),
            'ぶ' | 'ぷ' => out.push('ふ'),
            'べ' | 'ぺ' => out.push('へ'),
            'ぼ' | 'ぽ' => out.push('ほ'),
            'ゔ' => out.push('う'),
            'ゞ' => out.push('ゝ'),
            'ゟ' => out.push_str("より"),
            // Combining / standalone kana voiced marks in U+3099..=U+309C
            '\u{3099}' | '\u{309A}' => {}
            '゛' | '゜' => out.push(' '),
            // Katakana dakuten / handakuten
            'ガ' => out.push('カ'),
            'ギ' => out.push('キ'),
            'グ' => out.push('ク'),
            'ゲ' => out.push('ケ'),
            'ゴ' => out.push('コ'),
            'ザ' => out.push('サ'),
            'ジ' => out.push('シ'),
            'ズ' => out.push('ス'),
            'ゼ' => out.push('セ'),
            'ゾ' => out.push('ソ'),
            'ダ' => out.push('タ'),
            'ヂ' => out.push('チ'),
            'ヅ' => out.push('ツ'),
            'デ' => out.push('テ'),
            'ド' => out.push('ト'),
            'バ' | 'パ' => out.push('ハ'),
            'ビ' | 'ピ' => out.push('ヒ'),
            'ブ' | 'プ' => out.push('フ'),
            'ベ' | 'ペ' => out.push('ヘ'),
            'ボ' | 'ポ' => out.push('ホ'),
            'ヴ' => out.push('ウ'),
            'ヷ' => out.push('ワ'),
            'ヸ' => out.push('ヰ'),
            'ヹ' => out.push('ヱ'),
            'ヺ' => out.push('ヲ'),
            'ヾ' => out.push('ヽ'),
            'ヿ' => out.push_str("コト"),
            _ => out.push(ch),
        }
    }
    out
}

/// Collapse battle-OCR trailing `++` to `+`, leaving `+++` intact as invalid.
///
/// Mirrors `server/gk/agent/ocr_norm.py:collapse_double_plus`.
pub fn collapse_double_plus(text: &str) -> String {
    if text.ends_with("++") && !text.ends_with("+++") {
        text[..text.len() - 1].to_string()
    } else {
        text.to_string()
    }
}

fn map_jp_ocr_confusable(c: char) -> char {
    match c {
        '一' | '—' | '―' => 'ー',
        '二' => 'ニ',
        '力' => 'カ',
        '口' => 'ロ',
        '夕' => 'タ',
        // Visually identical hiragana/katakana HE glyphs.
        'ヘ' => 'へ',
        '查' => '査',
        '准' => '準',
        '别' => '別',
        // Small kana frequently misread by PP-OCR (e.g. `ゃる気+4` for `やる気+4`).
        'ぁ' => 'あ',
        'ぃ' => 'い',
        'ぅ' => 'う',
        'ぇ' => 'え',
        'ぉ' => 'お',
        'ゃ' => 'や',
        'ゅ' => 'ゆ',
        'ょ' => 'よ',
        'っ' => 'つ',
        'ァ' => 'ア',
        'ィ' => 'イ',
        'ゥ' => 'ウ',
        'ェ' => 'エ',
        'ォ' => 'オ',
        'ャ' => 'ヤ',
        'ュ' => 'ユ',
        'ョ' => 'ヨ',
        'ッ' => 'ツ',
        _ => c,
    }
}

/// NFKC + OCR kanji fixes + dakuten/handakuten folding + JP confusables + trailing `++` -> `+`.
///
/// Mirrors `server/gk/agent/ocr_norm.py:fold_jp_ocr`.
pub fn fold_jp_ocr(text: &str) -> String {
    let s = norm_ocr(text);
    let s = fold_dakuten(&s);
    let confusable_folded: String = s.chars().map(map_jp_ocr_confusable).collect();
    collapse_double_plus(&confusable_folded)
}

fn trailing_plus(text: &str) -> usize {
    text.bytes().rev().take_while(|&b| b == b'+').count()
}

fn findall_digits(s: &str) -> Vec<&str> {
    let mut out = Vec::new();
    let bytes = s.as_bytes();
    let mut i = 0;
    while i < bytes.len() {
        if bytes[i].is_ascii_digit() {
            let start = i;
            while i < bytes.len() && bytes[i].is_ascii_digit() {
                i += 1;
            }
            out.push(&s[start..i]);
        } else {
            i += 1;
        }
    }
    out
}

fn findall_signed_nums(s: &str) -> Vec<&str> {
    let mut out = Vec::new();
    let mut iter = s.char_indices().peekable();
    while let Some((start, ch)) = iter.next() {
        let is_sign = matches!(ch, '+' | '-' | '−');
        if is_sign {
            let Some(&(digit_start, next_ch)) = iter.peek() else {
                continue;
            };
            if !next_ch.is_ascii_digit() {
                continue;
            }
            let mut end = digit_start;
            while let Some(&(pos, c)) = iter.peek() {
                if c.is_ascii_digit() {
                    end = pos + c.len_utf8();
                    iter.next();
                } else {
                    break;
                }
            }
            if let Some(&(pos, '%')) = iter.peek() {
                end = pos + 1;
                iter.next();
            }
            out.push(&s[start..end]);
        } else if ch.is_ascii_digit() {
            let mut end = start + ch.len_utf8();
            while let Some(&(pos, c)) = iter.peek() {
                if c.is_ascii_digit() {
                    end = pos + c.len_utf8();
                    iter.next();
                } else {
                    break;
                }
            }
            if let Some(&(pos, '%')) = iter.peek() {
                end = pos + 1;
                iter.next();
            }
            out.push(&s[start..end]);
        }
    }
    out
}

fn findall_signs(s: &str) -> Vec<char> {
    s.chars()
        .filter(|&c| matches!(c, '+' | '-' | '−' | '%'))
        .collect()
}

/// Resolve `observed` against canonical `candidates` with digit-strict unique-margin matching.
///
/// Mirrors `server/gk/agent/ocr_norm.py:match_canonical`.
/// Never call on payment totals, balances, or danger dialogs.
pub fn match_canonical<S: AsRef<str>>(
    observed: &str,
    candidates: &[S],
    opts: &MatchCanonicalOptions,
) -> Option<String> {
    let obs_raw = collapse_double_plus(&norm_ocr(observed));
    let obs_folded = fold_jp_ocr(observed);
    if obs_raw.is_empty() || obs_folded.is_empty() {
        return None;
    }

    let mut unique: Vec<&str> = Vec::new();
    let mut seen: HashSet<&str> = HashSet::new();
    for cand in candidates {
        let c = cand.as_ref();
        if c.is_empty() || !seen.insert(c) {
            continue;
        }
        unique.push(c);
    }
    if unique.is_empty() {
        return None;
    }

    let exact_raw: Vec<&str> = unique
        .iter()
        .copied()
        .filter(|c| collapse_double_plus(&norm_ocr(c)) == obs_raw)
        .collect();
    if exact_raw.len() == 1 {
        return Some(exact_raw[0].to_string());
    }
    if exact_raw.len() > 1 {
        return None;
    }

    let obs_plus = trailing_plus(&obs_folded);
    let obs_cmp = if opts.preserve_plus {
        obs_folded.as_str()
    } else {
        obs_folded.trim_end_matches('+')
    };
    let obs_raw_cmp = if opts.preserve_plus {
        obs_raw.as_str()
    } else {
        obs_raw.trim_end_matches('+')
    };

    let (obs_digits, obs_signed, obs_signs) = if opts.exact_digits {
        (
            findall_digits(obs_cmp),
            findall_signed_nums(obs_cmp),
            findall_signs(obs_cmp),
        )
    } else {
        (Vec::new(), Vec::new(), Vec::new())
    };

    let mut scored: Vec<(f64, &str)> = Vec::new();
    for &cand in &unique {
        let c_raw = collapse_double_plus(&norm_ocr(cand));
        let c_folded = fold_jp_ocr(cand);
        if c_folded.is_empty() {
            continue;
        }
        if opts.preserve_plus && trailing_plus(&c_folded) != obs_plus {
            continue;
        }
        let c_cmp = if opts.preserve_plus {
            c_folded.as_str()
        } else {
            c_folded.trim_end_matches('+')
        };
        let c_raw_cmp = if opts.preserve_plus {
            c_raw.as_str()
        } else {
            c_raw.trim_end_matches('+')
        };
        if opts.exact_digits
            && (findall_digits(c_cmp) != obs_digits
                || findall_signed_nums(c_cmp) != obs_signed
                || findall_signs(c_cmp) != obs_signs)
        {
            continue;
        }
        let folded_ratio = sequence_matcher_ratio(obs_cmp, c_cmp);
        let raw_ratio = sequence_matcher_ratio(obs_raw_cmp, c_raw_cmp);
        let score = 0.90 * folded_ratio + 0.10 * raw_ratio;
        scored.push((score, cand));
    }

    if scored.is_empty() {
        return None;
    }
    scored.sort_by(|a, b| b.0.total_cmp(&a.0));
    let (best_score, best_cand) = scored[0];
    if best_score < opts.min_similarity {
        return None;
    }
    if scored.len() >= 2 && best_score - scored[1].0 < opts.min_margin {
        return None;
    }
    Some(best_cand.to_string())
}

/// True for a tiny stateless icon glyph (e.g. `'😂'`, `'C'`, `'M'`) aligned next to Japanese text,
/// evaluated in full `f64` box precision.
///
/// Mirrors `server/gk/agent/ocr_norm.py:is_aligned_icon_glyph`.
/// Rejects currency `'P'` by default, digits, signs, Japanese text, and unaligned standalone tokens.
pub fn is_aligned_icon_glyph_f64(
    el: &OcrBox<'_>,
    peers: &[OcrBox<'_>],
    self_idx: Option<usize>,
    opts: &IconGlyphOptions,
) -> bool {
    if el.kind != "text" || !el.state.is_empty() {
        return false;
    }
    let [ex, _ey, ew, eh] = el.box_xywh;
    if let Some(min_x) = opts.min_x {
        if ex < min_x {
            return false;
        }
    }
    if let Some(max_w) = opts.max_width {
        if ew >= max_w {
            return false;
        }
    }
    if let Some(max_h) = opts.max_height {
        if eh >= max_h {
            return false;
        }
    }
    let t = norm_ocr(el.text);
    let char_count = t.chars().count();
    if !(1..=2).contains(&char_count) {
        return false;
    }
    let is_single_letter = char_count == 1
        && t.chars().next().is_some_and(|ch| ch.is_ascii_alphabetic())
        && !opts.exclude.iter().any(|ex_tok| ex_tok == &t);
    let is_symbol_glyph = !t.chars().any(is_non_pictogram_char);
    if !(is_single_letter || is_symbol_glyph) {
        return false;
    }

    let [ecx, ecy] = el.centre();
    let limit = opts.max_gap_ratio * ew;
    for (idx, peer) in peers.iter().enumerate() {
        if std::ptr::eq(peer, el) || self_idx == Some(idx) {
            continue;
        }
        if peer.kind != "text" && peer.kind != "button" {
            continue;
        }
        if !norm_ocr(peer.text).chars().any(is_jp_char) {
            continue;
        }
        let [px, _py, pw, ph] = peer.box_xywh;
        let [_pcx, pcy] = peer.centre();
        if (pcy - ecy).abs() >= ph / 2.0 {
            continue;
        }
        let dx_before = px - ecx;
        if (0.0..limit).contains(&dx_before) {
            return true;
        }
        if opts.allow_after {
            let dx_after = ecx - (px + pw);
            if (0.0..limit).contains(&dx_after) {
                return true;
            }
        }
    }
    false
}

/// True for a tiny stateless icon glyph (e.g. `'😂'`, `'C'`, `'M'`) aligned next to Japanese text.
///
/// Convenience wrapper over [`is_aligned_icon_glyph_f64`] for [`ElementInput`] scenes.
pub fn is_aligned_icon_glyph(
    el: &ElementInput,
    peers: &[ElementInput],
    self_idx: Option<usize>,
    opts: &IconGlyphOptions,
) -> bool {
    let target = OcrBox {
        kind: &el.kind,
        state: &el.state,
        text: &el.text,
        box_xywh: el.box_or_default().map(f64::from),
    };
    let mut resolved_self = self_idx;
    let peer_boxes: Vec<OcrBox<'_>> = peers
        .iter()
        .enumerate()
        .map(|(i, p)| {
            if std::ptr::eq(p, el) {
                resolved_self = Some(i);
            }
            OcrBox {
                kind: &p.kind,
                state: &p.state,
                text: &p.text,
                box_xywh: p.box_or_default().map(f64::from),
            }
        })
        .collect();
    is_aligned_icon_glyph_f64(&target, &peer_boxes, resolved_self, opts)
}

fn is_one_or_two_digits_dot_one_digit(s: &str) -> bool {
    let bytes = s.as_bytes();
    match bytes.len() {
        3 => bytes[0].is_ascii_digit() && bytes[1] == b'.' && bytes[2].is_ascii_digit(),
        4 => {
            bytes[0].is_ascii_digit()
                && bytes[1].is_ascii_digit()
                && bytes[2] == b'.'
                && bytes[3].is_ascii_digit()
        }
        _ => false,
    }
}

/// Parse a `DD.D%` rate allowing at most one leading icon glyph (`公28.9%`, `A20.1%`, `▲28.9%`).
///
/// Mirrors `server/gk/agent/ocr_norm.py:parse_pct_with_icon`.
pub fn parse_pct_with_icon(text: &str) -> Option<f64> {
    let cleaned = strip_icon_glyphs(text, false);
    let body = cleaned.strip_suffix('%')?;
    if is_one_or_two_digits_dot_one_digit(body) {
        return body.parse::<f64>().ok();
    }
    let first = body.chars().next()?;
    if !first.is_ascii_digit() && !first.is_whitespace() {
        let rest = &body[first.len_utf8()..];
        if is_one_or_two_digits_dot_one_digit(rest) {
            return rest.parse::<f64>().ok();
        }
    }
    None
}

/// Returns true when `text` contains a Producer Level token (`PLv` / `PLV` + optional
/// ASCII whitespace + ASCII digit, e.g. `PLv 70`, `PLV69`).
pub(crate) fn has_plv_token(text: &str) -> bool {
    let bytes = text.as_bytes();
    if bytes.len() < 4 {
        return false;
    }
    for i in 0..=bytes.len() - 4 {
        if bytes[i].eq_ignore_ascii_case(&b'p')
            && bytes[i + 1].eq_ignore_ascii_case(&b'l')
            && bytes[i + 2].eq_ignore_ascii_case(&b'v')
        {
            let mut j = i + 3;
            while j < bytes.len() && bytes[j].is_ascii_whitespace() {
                j += 1;
            }
            if j < bytes.len() && bytes[j].is_ascii_digit() {
                return true;
            }
        }
    }
    false
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn strip_icon_glyphs_matches_dec16_and_currency_cases() {
        let cases = [
            ("? 元気追加", "元気追加"),
            ("？ 元気追加", "元気追加"),
            ("P 集中+ 40", "集中+40"),
            ("スキルカード強化 P 追加 70", "スキルカード強化追加70"),
            ("削除 ©100", "削除100"),
            ("℗ パラメータ+ 40", "パラメータ+40"),
            ("® 集中+", "集中+"),
            ("☃ 強化 100", "強化100"),
            ("○元気+9", "元気+9"),
            ("●集中+5", "集中+5"),
            ("◎集中+5", "集中+5"),
            ("$100", "100"),
            ("¥200", "200"),
            ("￥200", "200"),
            ("😂 好調4ターン", "好調4ターン"),
            ("Ⓟ 70", "70"),
            ("PERFECT", "PERFECT"),
            ("SPレッスン", "SPレッスン"),
            ("UP!", "UP!"),
            ("小悪魔になっちゃえ♪", "小悪魔になっちゃえ♪"),
            ("♡ハートの合図", "♡ハートの合図"),
            ("好調+1", "好調+1"),
            ("コスト値-", "コスト値-"),
            ("", ""),
        ];
        for (raw, expected) in cases {
            assert_eq!(strip_icon_glyphs(raw, true), expected, "raw={raw:?}");
        }
        assert_eq!(strip_icon_glyphs("Pドリンク", false), "Pドリンク");
        assert_eq!(strip_icon_glyphs("© Pドリンク", false), "Pドリンク");
        assert_eq!(strip_icon_glyphs("P28.9%", false), "P28.9%");
        assert_eq!(strip_icon_glyphs("Ⓟ 70", false), "P70");
    }

    #[test]
    fn fold_dakuten_and_double_plus() {
        assert_eq!(fold_dakuten("バパハ"), "ハハハ");
        assert_eq!(fold_dakuten("アドリプ+"), "アトリフ+");
        assert_eq!(fold_dakuten("アドリブ+"), "アトリフ+");
        assert_eq!(fold_dakuten("ばぱは"), "ははは");
        assert_eq!(fold_dakuten("ヴゔ"), "ウう");
        assert_eq!(collapse_double_plus("アドリブ++"), "アドリブ+");
        assert_eq!(collapse_double_plus("アドリブ+++"), "アドリブ+++");
        assert_eq!(collapse_double_plus("アドリブ+"), "アドリブ+");
        assert_eq!(collapse_double_plus("++"), "+");
    }

    #[test]
    fn fold_jp_ocr_equivalences_and_plus_distinction() {
        let pairs = [
            ("アドリプ+", "アドリブ+"),
            ("アドリプ++", "アドリブ+"),
            ("エキサイト++", "エキサイト+"),
            ("スタンドプレ一", "スタンドプレー"),
            ("スタンドプレ―", "スタンドプレー"),
            ("スタンドプレ—", "スタンドプレー"),
            ("ゃる気+4", "やる気+4"),
            ("ャル気+4", "ヤル気+4"),
            ("レッスン開始時", "レツスン開始時"),
            (
                "「メ二ュー>設定」からいつでも変更できます。",
                "「メニュー>設定」からいつでも変更できます。",
            ),
            ("スキル力ード", "スキルカード"),
            ("プ口デューサー", "プロデューサー"),
            ("ス夕ミナ", "スタミナ"),
            ("審查基准", "審査基準"),
            ("特别指導", "特別指導"),
            ("１ターン", "1ターン"),
            ("（SSR）", "(SSR)"),
            ("ｱﾄﾞﾘﾌﾞ+", "アドリブ+"),
        ];
        for (a, b) in pairs {
            assert_eq!(fold_jp_ocr(a), fold_jp_ocr(b), "a={a:?} b={b:?}");
        }
        assert_eq!(fold_jp_ocr("アドリブ++"), fold_jp_ocr("アドリブ+"));
        assert_ne!(fold_jp_ocr("アドリブ+++"), fold_jp_ocr("アドリブ+"));
        assert_ne!(fold_jp_ocr("アドリブ"), fold_jp_ocr("アドリブ+"));
    }

    #[test]
    fn match_canonical_confusables_digits_plus_and_margins() {
        let opts = MatchCanonicalOptions::default();
        assert_eq!(
            match_canonical("アドリプ++", &["アドリブ", "アドリブ+", "静かな意志+"], &opts).as_deref(),
            Some("アドリブ+")
        );
        assert_eq!(
            match_canonical(
                "好調消費1タン",
                &["好調消費1ターン", "好調消費0ターン", "集中+5"],
                &opts,
            )
            .as_deref(),
            Some("好調消費1ターン")
        );
        assert_eq!(
            match_canonical("アイスコー", &["アイスコーヒー", "初星水", "初星湯", "リカバリドリンク"], &opts)
                .as_deref(),
            Some("アイスコーヒー")
        );
        assert_eq!(
            match_canonical(
                "近リカバリドリンク",
                &["アイスコーヒー", "ビタミンドリンク", "リカバリドリンク"],
                &opts,
            )
            .as_deref(),
            Some("リカバリドリンク")
        );
        assert_eq!(
            match_canonical(
                "「メニュ>設定」からいつでも変更できます。",
                &["「メニュー>設定」からいつでも変更できます。"],
                &opts,
            )
            .as_deref(),
            Some("「メニュー>設定」からいつでも変更できます。")
        );

        // Digit and sign strictness
        assert_eq!(match_canonical("好調消費1タン", &["好調消費0ターン"], &opts), None);
        assert_eq!(match_canonical("好調消費0ターン", &["好調消費1ターン"], &opts), None);
        assert_eq!(match_canonical("70", &["40"], &opts), None);
        assert_eq!(match_canonical("71", &["70", "40"], &opts), None);
        assert_eq!(match_canonical("集中+4", &["集中+3", "集中+5"], &opts), None);
        assert_eq!(match_canonical("パラメータ-10", &["パラメータ+10"], &opts), None);
        assert_eq!(match_canonical("元気の180%", &["元気の180"], &opts), None);
        assert_eq!(match_canonical("コスト値-", &["コスト値", "コスト値+"], &opts), None);

        let loose_digits = MatchCanonicalOptions {
            exact_digits: false,
            ..opts
        };
        assert_eq!(
            match_canonical("好調消費1ターン", &["好調消費0ターン"], &loose_digits).as_deref(),
            Some("好調消費0ターン")
        );

        // Plus preservation
        assert_eq!(match_canonical("アドリブ", &["アドリブ+"], &opts), None);
        assert_eq!(match_canonical("アドリブ+", &["アドリブ"], &opts), None);
        assert_eq!(match_canonical("アドリプ+++", &["アドリブ+"], &opts), None);
        let loose_plus = MatchCanonicalOptions {
            preserve_plus: false,
            ..opts
        };
        assert_eq!(
            match_canonical("アドリブ", &["アドリブ+"], &loose_plus).as_deref(),
            Some("アドリブ+")
        );

        // Ambiguity and low similarity
        assert_eq!(match_canonical("初星", &["初星水", "初星湯"], &opts), None);
        assert_eq!(match_canonical("ハグ", &["バグ", "パグ"], &opts), None);
        assert_eq!(
            match_canonical("バグ", &["バグ", "パグ"], &opts).as_deref(),
            Some("バグ")
        );
        assert_eq!(match_canonical("あいうえお", &["あいうえか", "あいうえき"], &opts), None);
        assert_eq!(match_canonical("プロテイン", &["初星ホエイプロテイン"], &opts), None);
        assert_eq!(match_canonical("", &["初星水"], &opts), None);
        assert_eq!(match_canonical::<&str>("初星水", &[], &opts), None);
    }

    #[test]
    fn is_aligned_icon_glyph_geometry_and_filters() {
        let jp_row = ElementInput::with_box("text", "元気+9", [0.413, 0.485, 0.133, 0.026]);
        let focus_row = ElementInput::with_box("text", "集中+5", [0.420, 0.456, 0.128, 0.026]);
        let good_row = ElementInput::with_box("text", "好調4ターン", [0.389, 0.176, 0.204, 0.025]);
        let opts = IconGlyphOptions::default();

        for (glyph, peer, b) in [
            ("C", &jp_row, [0.376, 0.488, 0.054, 0.020]),
            ("O", &jp_row, [0.376, 0.488, 0.054, 0.020]),
            ("M", &focus_row, [0.363, 0.451, 0.067, 0.037]),
            ("😂", &good_row, [0.343, 0.176, 0.059, 0.024]),
            ("○", &good_row, [0.343, 0.176, 0.059, 0.024]),
        ] {
            let el = ElementInput::with_box("text", glyph, b);
            let peers = [el.clone(), peer.clone()];
            assert!(
                is_aligned_icon_glyph(&peers[0], &peers, Some(0), &opts),
                "expected glyph {glyph:?} to match"
            );
        }

        let bad_cases = [
            ElementInput::with_box("text", "P", [0.343, 0.176, 0.059, 0.024]),
            ElementInput::with_box("text", "5", [0.343, 0.176, 0.059, 0.024]),
            ElementInput::with_box("text", "+", [0.343, 0.176, 0.059, 0.024]),
            ElementInput::with_box("text", "−", [0.343, 0.176, 0.059, 0.024]),
            ElementInput::with_box("text", "好", [0.343, 0.176, 0.059, 0.024]),
            ElementInput::with_box("text", "SR", [0.343, 0.176, 0.059, 0.024]),
            ElementInput::with_box("button", "C", [0.343, 0.176, 0.059, 0.024]).with_state("secondary"),
            ElementInput::with_box("text", "😂", [0.200, 0.176, 0.059, 0.024]),
            ElementInput::with_box("text", "😂", [0.343, 0.250, 0.059, 0.024]),
        ];
        for bad in bad_cases {
            let peers = [bad.clone(), good_row.clone()];
            assert!(
                !is_aligned_icon_glyph(&peers[0], &peers, Some(0), &opts),
                "expected {bad:?} to be rejected"
            );
        }

        let after_m = ElementInput::with_box("text", "M", [0.450, 0.712, 0.050, 0.027]);
        let left_jp = ElementInput::with_box("text", "以降、ターン終了時、", [0.115, 0.712, 0.324, 0.027]);
        let peers = [left_jp, after_m];
        assert!(!is_aligned_icon_glyph(&peers[1], &peers, Some(1), &opts));
        let allow_after = IconGlyphOptions {
            allow_after: true,
            ..opts
        };
        assert!(is_aligned_icon_glyph(&peers[1], &peers, Some(1), &allow_after));
    }

    #[test]
    fn parse_pct_with_icon_handles_icons_and_rejects_invalid() {
        assert_eq!(parse_pct_with_icon("20.1%"), Some(20.1));
        assert_eq!(parse_pct_with_icon("公28.9%"), Some(28.9));
        assert_eq!(parse_pct_with_icon("A20.1%"), Some(20.1));
        assert_eq!(parse_pct_with_icon("六20.1%"), Some(20.1));
        assert_eq!(parse_pct_with_icon("▲28.9%"), Some(28.9));
        assert_eq!(parse_pct_with_icon("☃28.9%"), Some(28.9));
        assert_eq!(parse_pct_with_icon("P28.9%"), Some(28.9));
        assert_eq!(parse_pct_with_icon("AB28.9%"), None);
        assert_eq!(parse_pct_with_icon("128.9%"), None);
        assert_eq!(parse_pct_with_icon("28.9"), None);
    }

    #[test]
    fn nfkc_ellipsis_celsius_voiced_marks_and_f64_boundary_and_exclude() {
        // Ellipsis, degree Celsius, double punctuation, and standalone voiced marks
        assert_eq!(strip_icon_glyphs("こうかい……？+", true), "こうかい......+");
        assert_eq!(fold_jp_ocr("こうかい……？+"), "こうかい......?+");
        assert_eq!(fold_jp_ocr("気になる……"), "気になる......");
        assert_eq!(strip_icon_glyphs("37℃", true), "37C");
        assert_eq!(fold_jp_ocr("37℃"), "37°C");
        assert_eq!(fold_jp_ocr("か゛"), "か");
        assert_eq!(fold_jp_ocr("カ゜"), "カ");
        assert_eq!(fold_jp_ocr("゛"), "");
        assert_eq!(fold_jp_ocr("゜"), "");
        assert_eq!(strip_icon_glyphs("か゛", true), "か\u{3099}");
        assert_eq!(strip_icon_glyphs("‼", true), "!!");
        assert_eq!(strip_icon_glyphs("⁇", true), "");
        assert_eq!(strip_icon_glyphs("⁈", true), "!");
        assert_eq!(strip_icon_glyphs("⁉", true), "!");
        assert_eq!(fold_jp_ocr("‼"), "!!");
        assert_eq!(fold_jp_ocr("⁇"), "??");
        assert_eq!(fold_jp_ocr("⁈"), "?!");
        assert_eq!(fold_jp_ocr("⁉"), "!?");

        // Exact f64 boundary check: 0.376 must NOT fail min_x=0.376 due to f32 truncation
        let icon = OcrBox {
            kind: "text",
            state: "",
            text: "C",
            box_xywh: [0.376, 0.488, 0.054, 0.020],
        };
        let peer = OcrBox {
            kind: "text",
            state: "",
            text: "元気+9",
            box_xywh: [0.413, 0.485, 0.133, 0.026],
        };
        let peers = [icon, peer];
        let exact_min_x = IconGlyphOptions {
            min_x: Some(0.376),
            ..IconGlyphOptions::default()
        };
        assert!(is_aligned_icon_glyph_f64(&peers[0], &peers, Some(0), &exact_min_x));

        // Exact string membership in `exclude`: {"CC"} must NOT exclude single-char "C"
        let exclude_cc = IconGlyphOptions {
            exclude: vec!["CC".to_string()],
            ..IconGlyphOptions::default()
        };
        assert!(is_aligned_icon_glyph_f64(&peers[0], &peers, Some(0), &exclude_cc));
    }

    #[test]
    fn unified_normalizer_fixes_simplified_betsu_consistently_across_modules() {
        // Active drift regression test: `'别' => '別'`, `'絕' => '絶'`, and `'黑' => '黒'` must
        // apply identically across `ocr_norm`, `guard`, and `screen`.
        assert_eq!(fix_ocr_char('别'), '別');
        assert_eq!(fix_ocr_char('絕'), '絶');
        assert_eq!(fix_ocr_char('黑'), '黒');
        assert_eq!(norm_ocr("特别 指導"), "特別指導");
        assert_eq!(norm_ocr("絕好調1ターン"), "絶好調1ターン");
        assert_eq!(norm_ocr("初星黑酢"), "初星黒酢");
        assert_eq!(strip_icon_glyphs("℗ 特别指導", true), "特別指導");
        assert_eq!(fold_jp_ocr("特别指導"), "特別指導");
        assert_eq!(fold_jp_ocr("絕好調1ターン"), "絶好調1ターン");
        assert_eq!(fold_jp_ocr("初星黑酢"), "初星黒酢");
        assert_eq!(crate::guard::norm_guard_text("特别 指導"), "特別指導");
        assert_eq!(crate::guard::norm_guard_text("初星黑酢"), "初星黒酢");
        assert_eq!(crate::screen::norm_scene_text("特别 指導"), "特別指導");
        assert_eq!(crate::screen::norm_scene_text("初星黑酢"), "初星黒酢");
        assert_eq!(crate::screen::clean_text("特别指導終了確認"), "特別指導終了確認");
        assert_eq!(crate::screen::clean_text("絕好調1ターン"), "絶好調1ターン");
        assert_eq!(crate::screen::clean_text("初星黑酢"), "初星黒酢");

        // Preset semantic boundaries:
        // 1. KATA_TA applies in guard/clean_text (non-cascading on `ス夕夕`), not in scene/ocr_norm.
        assert_eq!(crate::guard::norm_guard_text("ス夕ミナ"), "スタミナ");
        assert_eq!(crate::guard::norm_guard_text("ス夕夕"), "スタ夕");
        assert_eq!(crate::screen::norm_scene_text("ス夕ミナ"), "ス夕ミナ");
        assert_eq!(norm_ocr("ス夕ミナ"), "ス夕ミナ");
        // 2. Extended NFKC (ellipsis/circled) applies in ocr_norm, preserved in guard/screen.
        assert_eq!(norm_ocr("Ⓟ こうかい…"), "Pこうかい...");
        assert_eq!(crate::guard::norm_guard_text("こうかい…"), "こうかい…");
        // 3. NFKC_PRESERVE_SPACES preserves interior spaces, trims ends, and skips OCR kanji fixes.
        assert_eq!(
            normalize_text("  ４５/４５　￥370 特别 ", &TextNormOptions::NFKC_PRESERVE_SPACES),
            "45/45 ¥370 特别"
        );
    }

    #[test]
    fn contains_ui_select_cue_distinguishes_ui_prompts_from_tutor_clauses() {
        // Tutor effect clauses must NOT trigger UI selection cues.
        assert!(!contains_ui_select_cue(
            "山札か捨札にあるスキルカードを選択し、手札に移動"
        ));
        assert!(!contains_ui_select_cue(
            "山札か捨札にあるスキルカードを選択し、手札に"
        ));
        assert!(!contains_ui_select_cue(
            "山札か捨札にあるスキルカードを選択し、保留に移動"
        ));
        // Real UI prompts, buttons, and confirmation modals MUST trigger.
        for prompt in [
            "選択",
            "選択する",
            "選択中",
            "選択肢",
            "選択してください",
            "スキルカードを選択してください",
            "選択したスキルカードを削除しますか？",
            "スキルカードを選択しますか？",
            "保持しておくドリンクを選択",
            "Pドリンク選択",
            "スキルカード選択",
            "行動を選択",
            "山札か捨札にあるスキルカードを選択し、手札に 保持しておくドリンクを選択",
        ] {
            assert!(
                contains_ui_select_cue(prompt),
                "expected UI select cue for {prompt:?}"
            );
        }
    }
}
