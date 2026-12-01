//! Multi-leg repricing over a grid, with the accuracy guard (PRD 5.4, C.2).
//!
//! "A 40-leg book across a 25x15 spot-vol grid is 15,000 repricings."
//!
//! Every cell reprices the whole book, so the loop is the hot path and the
//! guard is what keeps it honest: a stratified sample of cells is priced both
//! ways, and if the fast path has drifted past tolerance the affected region is
//! repriced exactly. The badge the node shows says which happened.

use std::rc::Rc;

use crate::american;
use crate::andersen_lake::{self as al, PremiumTable, Solver};
use crate::bsm::{self, Greeks, Inputs, OptionType};
use crate::dividends::{CashDividend, DividendLadder};

#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum Style {
    European,
    American,
}

/// One position in the book.
#[derive(Clone, Copy, Debug)]
pub struct Leg {
    pub strike: f64,
    pub time: f64,
    pub kind: OptionType,
    pub style: Style,
    /// Signed: negative is short.
    pub quantity: f64,
    /// Contract multiplier, 100 for listed US equity options.
    pub multiplier: f64,
    /// Per-leg vol, before the grid's vol shift.
    pub vol: f64,
}

/// Market state the whole book shares.
#[derive(Clone, Copy, Debug)]
pub struct Market {
    pub spot: f64,
    pub rate: f64,
    pub dividend: f64,
}

/// How much time this grid may spend on American legs.
///
/// The accuracy of the American solver is bought in iterations, and the PRD's
/// 90ms p95 and 40ms median do not stretch to the same scheme on every surface:
/// the engine meets both, a browser on a book of forty American legs meets the
/// p95 and not the median.
/// This is the lever, and the canvas is expected to drag at `Draft` and settle
/// at `Standard` the way it already drops detail while panning (PRD 3.6).
///
/// **The quality belongs in the cache key.** A draft cell and a standard cell
/// are different numbers computed by different code, and a cache that confused
/// them would serve a dragged approximation as though the server had confirmed
/// it — which is the flickering-tick failure of PRD 7.1 wearing a different
/// hat. `GridResult::quality` reports what was used so the caller can key on it.
#[derive(Clone, Copy, Debug, PartialEq, Eq, Default)]
pub enum Quality {
    /// For a grid under the cursor. Coarser, and deliberately unchecked.
    Draft,
    /// The default, and what the server computes. Guarded.
    #[default]
    Standard,
    /// For a position an analyst pinned. The guard's own reference, so there is
    /// nothing finer left to check it against.
    Exact,
}

impl Quality {
    fn scheme(self) -> al::Scheme {
        match self {
            Quality::Draft => al::DRAFT,
            Quality::Standard => al::FAST,
            Quality::Exact => al::ACCURATE,
        }
    }

    /// Whether the grid checks itself at this quality.
    ///
    /// `Draft` does not, because a guard costs more than the quality level
    /// saves — and `Exact` does not, because the only thing finer than the
    /// reference is the reference.
    fn guarded(self) -> bool {
        self == Quality::Standard
    }
}

/// The axes. The PRD's worked example is 25 spots by 15 vols.
#[derive(Clone, Debug)]
pub struct GridSpec {
    /// Multiplicative shocks to spot: 1.0 is unchanged.
    pub spot_shocks: Vec<f64>,
    /// Additive shifts to vol, in vol points: 0.0 is unchanged.
    pub vol_shifts: Vec<f64>,
    /// Days of time decay applied to every leg.
    pub time_decay_days: f64,
    /// How much time the American legs may take.
    pub quality: Quality,
}

impl GridSpec {
    pub fn cells(&self) -> usize {
        self.spot_shocks.len() * self.vol_shifts.len()
    }

    /// An evenly spaced grid, as a scenario node would build.
    pub fn linear(spot_steps: usize, spot_range: f64, vol_steps: usize, vol_range: f64) -> Self {
        let span = |n: usize, range: f64| -> Vec<f64> {
            if n <= 1 {
                return vec![0.0];
            }
            (0..n)
                .map(|i| -range + 2.0 * range * (i as f64) / ((n - 1) as f64))
                .collect()
        };
        GridSpec {
            spot_shocks: span(spot_steps, spot_range).into_iter().map(|s| 1.0 + s).collect(),
            vol_shifts: span(vol_steps, vol_range),
            time_decay_days: 0.0,
            quality: Quality::default(),
        }
    }
}

/// One cell: the book's value and aggregate Greeks under that shock.
#[derive(Clone, Copy, Debug, Default)]
pub struct Cell {
    pub value: f64,
    pub delta: f64,
    pub gamma: f64,
    pub vega: f64,
    pub theta: f64,
    /// True when this cell was escalated to the exact lattice.
    pub exact: bool,
}

#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum GuardOutcome {
    /// No American legs; nothing to approximate.
    NotNeeded,
    /// Sampled, and the approximation held.
    Passed,
    /// Sampled, drifted, and the affected region was repriced exactly.
    Escalated,
}

#[derive(Clone, Debug)]
pub struct GuardReport {
    pub outcome: GuardOutcome,
    pub sampled_cells: usize,
    /// Largest absolute price error found in the sample, in currency.
    pub max_error: f64,
    /// The tolerance that applied, in currency.
    pub tolerance: f64,
    pub escalated_cells: usize,
    /// What the node shows: "approx, max err 0.3 ticks", or the escalation.
    pub badge: String,
}

#[derive(Clone, Debug)]
pub struct GridResult {
    pub cells: Vec<Cell>,
    pub spot_count: usize,
    pub vol_count: usize,
    /// What the American legs were priced at. Part of this grid's identity:
    /// two results with different qualities are not interchangeable.
    pub quality: Quality,
    pub guard: GuardReport,
    /// Repricings performed, the fast path and any escalation together.
    pub repricings: usize,
    /// Andersen-Lake boundaries solved by this call, at the grid's scheme and
    /// the guard's together. Fewer than the book needs when a `TableCache`
    /// held the rest from an earlier call: a reprice after the spot moved
    /// solves none, and a timing taken that way is not a full reprice.
    pub boundary_solves: usize,
}

impl GridResult {
    pub fn cell(&self, spot_index: usize, vol_index: usize) -> Cell {
        self.cells[spot_index * self.vol_count + vol_index]
    }
}

#[derive(Clone, Copy, Debug)]
pub struct GuardConfig {
    /// Fraction of cells checked. C.2 says 2 percent.
    pub sample_fraction: f64,
    /// One tick, in currency. 0.01 for listed US equity options.
    pub tick_size: f64,
    /// Ticks of error tolerated before escalation.
    pub tolerance_ticks: f64,
    /// The other half of "whichever is tighter": bps of the position's notional.
    pub tolerance_bps_of_notional: f64,
    /// Seeds the stratified sample. Fixed, so a grid is reproducible and its
    /// cache key means something.
    pub seed: u64,
}

impl Default for GuardConfig {
    fn default() -> Self {
        GuardConfig {
            sample_fraction: 0.02,
            tick_size: 0.01,
            tolerance_ticks: 0.5,
            tolerance_bps_of_notional: 25.0,
            seed: 0x5EED_1234_ABCD_0001,
        }
    }
}

/// Deterministic sampler. The guard must pick the same cells every run, or the
/// same grid produces different badges and its cache key stops meaning anything.
struct Lcg(u64);

impl Lcg {
    fn next_u64(&mut self) -> u64 {
        self.0 = self.0.wrapping_mul(6_364_136_223_846_793_005).wrapping_add(1_442_695_040_888_963_407);
        self.0
    }

    fn below(&mut self, bound: usize) -> usize {
        if bound == 0 {
            0
        } else {
            // The reduction happens in u64, before any narrowing. `as usize`
            // first would truncate to 32 bits on wasm32 and to 64 natively, so
            // the client and the server would sample *different cells* — and
            // the grid would carry two different badges and two different cache
            // keys for the same book. Found by the parity harness, which is
            // what it is for.
            ((self.next_u64() >> 11) % bound as u64) as usize
        }
    }
}

fn leg_inputs(leg: &Leg, market: &Market, spot: f64, vol_shift: f64, decay: f64) -> Inputs {
    Inputs {
        spot,
        strike: leg.strike,
        time: (leg.time - decay).max(0.0),
        rate: market.rate,
        dividend: market.dividend,
        vol: (leg.vol + vol_shift).max(1e-6),
        kind: leg.kind,
    }
}

/// The boundaries the grid will need, solved once each.
///
/// One per `(leg, volatility level)` — 600 for the PRD's 40-leg book over a
/// 25×15 grid, against 15,000 repricings. The exercise boundary does not depend
/// on the spot, so the entire spot axis reuses the same solve, and the
/// boundaries are held at a unit strike so each one serves its leg at any
/// strike too.
///
/// This is what makes Andersen-Lake affordable on a grid at all. Solved per
/// cell it costs 19µs a time, 285ms for the grid, three times the 90ms budget;
/// solved per `(leg, vol)` it is 600 solves at about 20µs, 12ms
/// (`examples/grid_bench.rs`).
///
/// Each boundary is held as the pricing integral's `PremiumTable`: the
/// integrand's times, discounts and boundary levels do not move with the spot
/// either, so the spot axis reuses those too and a cell is left with the
/// European price and two normal CDFs per node.
struct BoundaryCache<'a> {
    solver: &'a Solver,
    /// `legs × vol levels`, in that order. `None` where the solver has nothing
    /// to do: a European leg, a degenerate one, or a put (or mirrored call)
    /// with no interest to collect, which is its European twin.
    entries: Vec<Option<Rc<PremiumTable>>>,
    vol_count: usize,
}

impl<'a> BoundaryCache<'a> {
    fn build(
        solver: &'a Solver,
        book: &[Leg],
        market: &Market,
        grid: &GridSpec,
        decay: f64,
        tables: &mut TableCache,
    ) -> BoundaryCache<'a> {
        let vol_count = grid.vol_shifts.len();
        let mut entries = Vec::with_capacity(book.len() * vol_count);
        for leg in book {
            for &shift in &grid.vol_shifts {
                entries.push(if leg.style == Style::American {
                    tables.table(solver, &leg_inputs(leg, market, market.spot, shift, decay))
                } else {
                    None
                });
            }
        }
        BoundaryCache { solver, entries, vol_count }
    }

    fn get(&self, leg_index: usize, vol_index: usize) -> Option<&PremiumTable> {
        self.entries[leg_index * self.vol_count + vol_index].as_deref()
    }
}

/// Boundaries kept from one reprice to the next.
///
/// A boundary depends on the scheme, the rate, the dividend, the volatility and
/// the time to expiry — not on the spot, and not on the strike, since it is
/// held for a unit strike. When the market's spot ticks and nothing else moves,
/// a grid's 600 boundaries are the ones it solved last time, so the reprice is
/// left with the pricing integral at each cell.
///
/// Keyed on the exact bits of what the boundary depends on, and a hit returns
/// the table those bits produced, so a reprice through the cache gives the same
/// cells to the bit as one without it (`tests/pricing.rs`). A key that differs
/// in the last bit — a vol shift that rounds differently, a day of decay — is
/// a different boundary and is solved.
///
/// Bounded: past `capacity` tables the cache empties and starts again, which
/// keeps a long session from growing without limit at the cost of one full
/// reprice. A book that needs more tables in one reprice than the capacity
/// holds (the default 2,048 is 136 American legs across 15 vol levels at Draft,
/// fewer at Standard, where the guard's own solves are kept here too) empties
/// it partway through every reprice, so gains nothing from it — and loses
/// nothing either: the cells are the same, and the solves are the ones it
/// would have done without a cache. A table is about 2.3KB.
#[derive(Debug)]
pub struct TableCache {
    // Shared rather than copied: a table is 2.3KB, and copying it into the map,
    // out of it and into the grid cost a full reprice 3 to 5 percent.
    tables: std::collections::HashMap<[u64; 5], Rc<PremiumTable>>,
    capacity: usize,
    /// Boundaries solved through this cache, ever.
    pub solves: usize,
    /// Boundaries served from it instead.
    pub reused: usize,
}

impl Default for TableCache {
    fn default() -> Self {
        TableCache::with_capacity(2_048)
    }
}

impl TableCache {
    pub fn with_capacity(capacity: usize) -> TableCache {
        TableCache { tables: std::collections::HashMap::new(), capacity: capacity.max(1), solves: 0, reused: 0 }
    }

    pub fn len(&self) -> usize {
        self.tables.len()
    }

    pub fn is_empty(&self) -> bool {
        self.tables.is_empty()
    }

    pub fn clear(&mut self) {
        self.tables.clear();
    }

    /// The premium table for this contract's boundary at `solver`'s scheme,
    /// or `None` where there is no boundary to solve: a degenerate contract, or
    /// a put (or mirrored call) with no interest to collect, which is its
    /// European twin.
    fn table(&mut self, solver: &Solver, inputs: &Inputs) -> Option<Rc<PremiumTable>> {
        if inputs.is_degenerate() {
            return None;
        }
        // Calls are priced through the mirrored put, so the boundary they need
        // has the rate and dividend swapped.
        let (rate, dividend) = match inputs.kind {
            OptionType::Put => (inputs.rate, inputs.dividend),
            OptionType::Call => (inputs.dividend, inputs.rate),
        };
        if rate <= 0.0 {
            return None;
        }
        let s = solver.scheme;
        let scheme = (s.integration as u64) | (s.iterations as u64) << 16 | (s.collocation as u64) << 32 | (s.pricing as u64) << 48;
        let key = [scheme, rate.to_bits(), dividend.to_bits(), inputs.vol.to_bits(), inputs.time.to_bits()];
        if let Some(table) = self.tables.get(&key) {
            self.reused += 1;
            return Some(Rc::clone(table));
        }
        let boundary = solver.unit_put_boundary(rate, dividend, inputs.vol, inputs.time);
        let table = Rc::new(solver.premium_table(&boundary, rate, dividend, inputs.vol, inputs.time));
        if self.tables.len() >= self.capacity {
            self.tables.clear();
        }
        self.tables.insert(key, Rc::clone(&table));
        self.solves += 1;
        Some(table)
    }
}

/// The guard's reference prices, solved on first use and kept.
///
/// `american::exact_price` solves a boundary at the guard's scheme for every
/// call, and the guard asks for the same `(leg, volatility)` again whenever two
/// sampled cells share a vol level — and for a whole vol column at a time when
/// a stratum escalates. Holding each solve gives the same price, to the bit
/// (`Solver::price_on` is `price` split at the solve), without repeating it.
struct GuardCache<'t> {
    solver: &'static Solver,
    entries: Vec<Option<Option<Rc<PremiumTable>>>>,
    vol_count: usize,
    tables: &'t mut TableCache,
}

impl<'t> GuardCache<'t> {
    fn new(book: &[Leg], vol_count: usize, tables: &'t mut TableCache) -> GuardCache<'t> {
        GuardCache { solver: al::solver_for(al::GUARD), entries: vec![None; book.len() * vol_count], vol_count, tables }
    }

    fn price(&mut self, leg_index: usize, vol_index: usize, inputs: &Inputs) -> f64 {
        let solver = self.solver;
        let tables = &mut *self.tables;
        let entry = self.entries[leg_index * self.vol_count + vol_index]
            .get_or_insert_with(|| tables.table(solver, inputs));
        match entry {
            Some(table) => solver.price_on(inputs, table),
            None => american::exact_price(inputs),
        }
    }
}

fn fast_greeks(inputs: &Inputs, style: Style, table: Option<(&Solver, &PremiumTable)>) -> Greeks {
    match style {
        Style::European => bsm::greeks(inputs),
        Style::American => {
            // The approximation prices; the European Greeks carry the shape.
            // On the grid path that is the trade C.2 is making: Greeks accurate
            // enough to aggregate, prices measured by the guard.
            let mut g = bsm::greeks(inputs);
            g.price = match table {
                Some((solver, table)) => solver.price_on(inputs, table),
                None => al::fast_price(inputs),
            };
            g
        }
    }
}

fn price_book(
    book: &[Leg],
    market: &Market,
    spot: f64,
    vol_shift: f64,
    decay: f64,
    cache: Option<(&BoundaryCache<'_>, usize)>,
    mut exact: Option<&mut GuardCache<'_>>,
) -> Cell {
    let mut cell = Cell {
        exact: exact.is_some(),
        ..Default::default()
    };
    for (index, leg) in book.iter().enumerate() {
        let inputs = leg_inputs(leg, market, spot, vol_shift, decay);
        let scale = leg.quantity * leg.multiplier;
        let g = match (leg.style, cache, exact.as_deref_mut()) {
            // The guard's reference replaces the fast price, so it is not computed.
            (Style::American, Some((_, vol_index)), Some(guard)) => {
                Greeks { price: guard.price(index, vol_index, &inputs), ..bsm::greeks(&inputs) }
            }
            (style, cache, _) => {
                let table = cache.and_then(|(cache, vol_index)| {
                    cache.get(index, vol_index).map(|table| (cache.solver, table))
                });
                fast_greeks(&inputs, style, table)
            }
        };
        cell.value += g.price * scale;
        cell.delta += g.delta * scale;
        cell.gamma += g.gamma * scale;
        cell.vega += g.vega * scale;
        cell.theta += g.theta * scale;
    }
    cell
}

/// Reprices the book across the grid, then checks itself.
pub fn reprice_grid(
    book: &[Leg],
    market: &Market,
    grid: &GridSpec,
    config: &GuardConfig,
) -> GridResult {
    reprice_grid_with_dividends(book, market, grid, config, &[])
}

/// Tree steps to expiry for the dividend ladder at each quality.
///
/// Standard is 200 because that is what fits the 90ms budget on the worst
/// book there is — 40 American legs, all dividend-paying, 25×15 cells: 59ms
/// native at 200 steps, 95ms at 250 (`examples/div_grid_bench.rs`). Per
/// option it is within 0.80 ticks of an averaged 4,000-step tree on the
/// tests' schedule and 1.5 on the harsher ones in `div_fastpath_scan`; a
/// book's cells within 0.24 ticks per contract (`tests/pricing.rs`). Draft
/// is 150, Exact 600 for a pinned position.
fn dividend_steps(quality: Quality) -> usize {
    match quality {
        Quality::Draft => 150,
        Quality::Standard => 200,
        Quality::Exact => 600,
    }
}

/// The grid against a schedule of cash dividends (PRD 5.4).
///
/// With an empty schedule this is `reprice_grid`, bit for bit. With one,
/// European legs are Black-Scholes on the escrowed spot — exact under the
/// escrowed model — and American legs are read off a `DividendLadder`, one per
/// leg and vol level, because no closed-form stand-in comes within tens of
/// ticks of the tree (see `DividendLadder`). There is then nothing for the
/// guard to check: the American legs *are* the tree, at a step count the
/// quality sets, and the badge says so rather than reporting a guard pass it
/// did not run. Greeks keep the grid's convention: Black-Scholes on the
/// escrowed spot carries the shape, the tree the price.
///
/// Dividends are dated from today; a grid with time decay moves today forward,
/// so a dividend that went ex in the decay period is gone from it.
pub fn reprice_grid_with_dividends(
    book: &[Leg],
    market: &Market,
    grid: &GridSpec,
    config: &GuardConfig,
    dividends: &[CashDividend],
) -> GridResult {
    reprice_grid_reusing(book, market, grid, config, dividends, &mut TableCache::default())
}

/// `reprice_grid_with_dividends`, keeping its boundaries in `tables` for the
/// next call. The cells are the same to the bit either way; what changes is
/// how many boundaries are solved, which `GridResult::boundary_solves` reports.
/// The dividend path prices American legs on a tree and solves none.
pub fn reprice_grid_reusing(
    book: &[Leg],
    market: &Market,
    grid: &GridSpec,
    config: &GuardConfig,
    dividends: &[CashDividend],
    tables: &mut TableCache,
) -> GridResult {
    let decay = grid.time_decay_days / 365.0;
    let ahead: Vec<CashDividend> = dividends
        .iter()
        .filter(|d| d.time > decay && d.amount > 0.0)
        .map(|d| CashDividend { time: d.time - decay, amount: d.amount })
        .collect();
    if ahead.is_empty() {
        return reprice_grid_inner(book, market, grid, config, tables);
    }

    let spot_count = grid.spot_shocks.len();
    let vol_count = grid.vol_shifts.len();
    let steps = dividend_steps(grid.quality);
    let low = grid.spot_shocks.iter().copied().fold(f64::INFINITY, f64::min) * market.spot;
    let high = grid.spot_shocks.iter().copied().fold(0.0, f64::max) * market.spot;

    // One ladder per (American leg, vol level), centred on today's spot and
    // spanning the grid's spot axis in escrowed terms.
    let mut ladders: Vec<Option<DividendLadder>> = Vec::with_capacity(book.len() * vol_count);
    for leg in book {
        for &shift in &grid.vol_shifts {
            ladders.push(if leg.style == Style::American {
                let inputs = leg_inputs(leg, market, market.spot, shift, decay);
                let pv: f64 = ahead
                    .iter()
                    .filter(|d| d.time <= inputs.time)
                    .map(|d| d.amount * libm::exp(-inputs.rate * d.time))
                    .sum();
                let centre = market.spot - pv;
                let span = [low - pv, high - pv]
                    .iter()
                    .filter(|&&s| s > 0.0)
                    .map(|&s| libm::fabs(libm::log(s / centre)))
                    .fold(0.0, f64::max);
                DividendLadder::new(&inputs, &ahead, steps, span)
            } else {
                None
            });
        }
    }

    let mut cells = Vec::with_capacity(spot_count * vol_count);
    for &shock in &grid.spot_shocks {
        let spot = market.spot * shock;
        for (vol_index, &shift) in grid.vol_shifts.iter().enumerate() {
            let mut cell = Cell::default();
            for (index, leg) in book.iter().enumerate() {
                let inputs = leg_inputs(leg, market, spot, shift, decay);
                let pv: f64 = ahead
                    .iter()
                    .filter(|d| d.time <= inputs.time)
                    .map(|d| d.amount * libm::exp(-inputs.rate * d.time))
                    .sum();
                let escrowed = Inputs { spot: spot - pv, ..inputs };
                let mut g = if escrowed.spot > 0.0 { bsm::greeks(&escrowed) } else { Greeks { price: f64::NAN, ..Default::default() } };
                if leg.style == Style::American {
                    g.price = match &ladders[index * vol_count + vol_index] {
                        Some(ladder) => ladder.value(spot),
                        // Expired, or no vol: the option is its intrinsic value.
                        None => inputs.intrinsic(),
                    };
                }
                let scale = leg.quantity * leg.multiplier;
                cell.value += g.price * scale;
                cell.delta += g.delta * scale;
                cell.gamma += g.gamma * scale;
                cell.vega += g.vega * scale;
                cell.theta += g.theta * scale;
            }
            cells.push(cell);
        }
    }

    let american = book.iter().filter(|l| l.style == Style::American).count();
    let badge = if american > 0 {
        format!("cash dividends: American legs on a {steps}-step tree")
    } else {
        "cash dividends: escrowed, exact".to_string()
    };
    let repricings = cells.len() * book.len();
    GridResult {
        cells,
        spot_count,
        vol_count,
        quality: grid.quality,
        guard: GuardReport {
            outcome: GuardOutcome::NotNeeded,
            sampled_cells: 0,
            max_error: 0.0,
            tolerance: 0.0,
            escalated_cells: 0,
            badge,
        },
        repricings,
        boundary_solves: 0,
    }
}

fn reprice_grid_inner(
    book: &[Leg],
    market: &Market,
    grid: &GridSpec,
    config: &GuardConfig,
    tables: &mut TableCache,
) -> GridResult {
    let spot_count = grid.spot_shocks.len();
    let vol_count = grid.vol_shifts.len();
    let decay = grid.time_decay_days / 365.0;
    let solves_before = tables.solves;

    let solver = al::solver_for(grid.quality.scheme());
    let cache = BoundaryCache::build(solver, book, market, grid, decay, tables);

    let mut cells = Vec::with_capacity(spot_count * vol_count);
    for &shock in &grid.spot_shocks {
        for (vol_index, &shift) in grid.vol_shifts.iter().enumerate() {
            cells.push(price_book(book, market, market.spot * shock, shift, decay, Some((&cache, vol_index)), None));
        }
    }
    let mut repricings = cells.len() * book.len();

    // Two ways there is nothing to guard: no American leg to approximate, and no
    // quality level at which the grid checks itself. They are different
    // statements and the badge makes the difference visible — "exact" is a
    // claim, "draft, unchecked" is a warning.
    let has_american = book.iter().any(|leg| leg.style == Style::American);
    if !has_american || !grid.quality.guarded() {
        let badge = match (has_american, grid.quality) {
            (false, _) => "exact",
            (true, Quality::Draft) => "draft, unchecked",
            (true, _) => "exact",
        };
        return GridResult {
            cells,
            spot_count,
            vol_count,
            quality: grid.quality,
            guard: GuardReport {
                outcome: GuardOutcome::NotNeeded,
                sampled_cells: 0,
                max_error: 0.0,
                tolerance: 0.0,
                escalated_cells: 0,
                badge: badge.to_string(),
            },
            repricings,
            boundary_solves: tables.solves - solves_before,
        };
    }

    // Tolerance: half a tick, or 25bps of notional, whichever is tighter.
    //
    // Both have to be expressed on the basis the comparison actually happens
    // on, which is the *book's* value, not one option's. Half a tick is half a
    // tick on every contract in the book; comparing a per-share tolerance
    // against a book-value error would escalate every grid ever priced.
    let contracts: f64 = book.iter().map(|leg| leg.quantity.abs() * leg.multiplier).sum();
    let notional: f64 = book
        .iter()
        .map(|leg| leg.quantity.abs() * leg.multiplier * leg.strike)
        .sum();
    let tolerance = (config.tolerance_ticks * config.tick_size * contracts)
        .min(config.tolerance_bps_of_notional / 10_000.0 * notional);

    // Stratified by spot band: the approximation fails at the edges of the
    // spot axis, so a sample that ignores stratification can miss it entirely.
    let strata = spot_count.min(8).max(1);
    let per_stratum = ((cells.len() as f64 * config.sample_fraction) / strata as f64).ceil() as usize;
    let mut rng = Lcg(config.seed);
    let mut guard = GuardCache::new(book, vol_count, tables);

    let mut max_error: f64 = 0.0;
    let mut failing_strata = vec![false; strata];
    let mut sampled = 0usize;

    for stratum in 0..strata {
        let lo = stratum * spot_count / strata;
        let hi = ((stratum + 1) * spot_count / strata).max(lo + 1).min(spot_count);
        for _ in 0..per_stratum.max(1) {
            let si = lo + rng.below(hi - lo);
            let vi = rng.below(vol_count);
            let spot = market.spot * grid.spot_shocks[si];
            let shift = grid.vol_shifts[vi];

            let exact = price_book(book, market, spot, shift, decay, Some((&cache, vi)), Some(&mut guard));
            repricings += book.len();
            sampled += 1;

            let error = (exact.value - cells[si * vol_count + vi].value).abs();
            if error > max_error {
                max_error = error;
            }
            if error > tolerance {
                failing_strata[stratum] = true;
            }
        }
    }

    let mut escalated = 0usize;
    for (stratum, failed) in failing_strata.iter().enumerate() {
        if !failed {
            continue;
        }
        let lo = stratum * spot_count / strata;
        let hi = ((stratum + 1) * spot_count / strata).max(lo + 1).min(spot_count);
        for si in lo..hi {
            for vi in 0..vol_count {
                let spot = market.spot * grid.spot_shocks[si];
                cells[si * vol_count + vi] = price_book(
                    book,
                    market,
                    spot,
                    grid.vol_shifts[vi],
                    decay,
                    Some((&cache, vi)),
                    Some(&mut guard),
                );
                escalated += 1;
                repricings += book.len();
            }
        }
    }

    let outcome = if escalated > 0 {
        GuardOutcome::Escalated
    } else {
        GuardOutcome::Passed
    };
    let badge = match outcome {
        GuardOutcome::Escalated => format!("escalated: {escalated} cells repriced exact"),
        _ => format!(
            "approx, max err {:.1} ticks",
            if contracts > 0.0 { max_error / (config.tick_size * contracts) } else { 0.0 }
        ),
    };

    GridResult {
        cells,
        spot_count,
        vol_count,
        quality: grid.quality,
        guard: GuardReport {
            outcome,
            sampled_cells: sampled,
            max_error,
            tolerance,
            escalated_cells: escalated,
            badge,
        },
        repricings,
        boundary_solves: guard.tables.solves - solves_before,
    }
}

/// Aggregate Greeks for the book at the unshocked point (PRD 5.4).
pub fn book_greeks(book: &[Leg], market: &Market) -> Cell {
    price_book(book, market, market.spot, 0.0, 0.0, None, None)
}
