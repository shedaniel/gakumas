/// Pluggable RNG trait used by the exam simulator.
pub trait ExamRng {
    fn next_u64(&mut self) -> u64;

    /// Uniform `f64` in `[0.0, 1.0)` with 53 bits of precision.
    #[inline]
    fn next_f64(&mut self) -> f64 {
        ((self.next_u64() >> 11) as f64) * (1.0 / ((1u64 << 53) as f64))
    }

    /// Uniform integer in `0..upper`. Panics if `upper == 0`.
    fn gen_range(&mut self, upper: usize) -> usize {
        assert!(upper > 0, "gen_range upper bound must be > 0");
        if upper == 1 {
            return 0;
        }
        let u = upper as u64;
        // Lemire / rejection sampling for unbiased uniform range
        let threshold = u.wrapping_neg() % u;
        loop {
            let r = self.next_u64();
            if r >= threshold {
                return (r % u) as usize;
            }
        }
    }

    /// Fisher-Yates in-place shuffle.
    fn shuffle<T>(&mut self, slice: &mut [T]) {
        for i in (1..slice.len()).rev() {
            let j = self.gen_range(i + 1);
            slice.swap(i, j);
        }
    }

    /// Shuffle a pile of card instance indices (allows deck-coupled RNGs to key reshuffles).
    fn shuffle_instances(&mut self, pile: &mut [usize]) {
        self.shuffle(pile);
    }

    /// スキルカードサポート roll in `0..1000` for support `key` as card `inst` enters the hand on
    /// `turn`. Plain RNGs draw it from the main stream; a coupled `KeyedRng` keys it so the
    /// main stream (shuffles, random effects) does not depend on the supports.
    fn support_roll(&mut self, _turn: usize, _inst: usize, _key: u64) -> u32 {
        self.gen_range(1000) as u32
    }

    /// Pick a uniform random element from a non-empty slice.
    fn choose<'a, T>(&mut self, slice: &'a [T]) -> Option<&'a T> {
        if slice.is_empty() {
            None
        } else {
            let idx = self.gen_range(slice.len());
            Some(&slice[idx])
        }
    }
}

/// Fast deterministic `Xoshiro256++` PRNG seeded via `SplitMix64`.
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub struct Rng {
    s: [u64; 4],
}

impl Rng {
    pub fn seed_from_u64(mut seed: u64) -> Self {
        let mut next_sm = || {
            seed = seed.wrapping_add(0x9e3779b97f4a7c15);
            let mut z = seed;
            z = (z ^ (z >> 30)).wrapping_mul(0xbf58476d1ce4e5b9);
            z = (z ^ (z >> 27)).wrapping_mul(0x94d049bb133111eb);
            z ^ (z >> 31)
        };
        Self {
            s: [next_sm(), next_sm(), next_sm(), next_sm()],
        }
    }
}

impl ExamRng for Rng {
    #[inline]
    fn next_u64(&mut self) -> u64 {
        let result = (self.s[0].wrapping_add(self.s[3]))
            .rotate_left(23)
            .wrapping_add(self.s[0]);
        let t = self.s[1] << 17;
        self.s[2] ^= self.s[0];
        self.s[3] ^= self.s[1];
        self.s[1] ^= self.s[2];
        self.s[0] ^= self.s[3];
        self.s[2] ^= t;
        self.s[3] = self.s[3].rotate_left(45);
        result
    }
}
