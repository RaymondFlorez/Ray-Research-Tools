import numpy as np

from alphalytica.regimes.multistate import CategoricalHMM, MarkovChain, conflict_sequences, transitions


def test_markov_rows_sum_to_one():
    m = MarkovChain().fit(transitions(conflict_sequences(), year_to=1990))
    assert np.allclose(m.P_.sum(1), 1)


def test_hmm_recovers_well_separated_regimes():
    rng = np.random.default_rng(0)
    A = np.array([[0.9, 0.1], [0.1, 0.9]])
    B = np.array([[0.85, 0.1, 0.05], [0.05, 0.15, 0.8]])
    seqs = []
    for _ in range(150):
        z = rng.integers(2)
        o = []
        for _ in range(30):
            o.append(rng.choice(3, p=B[z]))
            z = rng.choice(2, p=A[z])
        seqs.append(np.array(o))
    h = CategoricalHMM(K=2, n_restarts=3, n_iter=100).fit(seqs)
    assert np.allclose(np.sort(np.diag(h.A_)), [0.9, 0.9], atol=0.05)
    assert abs(h.B_[0, 0] - 0.85) < 0.06
