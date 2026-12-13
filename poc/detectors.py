#!/usr/bin/env python3
"""Statistical and lightweight ML perturbation detectors for multisensor RF streams.

All detectors are fit strictly on standardized training baseline vectors Z_train
and calibrate their alarm thresholds on Z_train quantiles (never on validation data).
"""

import math
import numpy as np


def _calibrate_threshold(scores, quantile=0.99, margin=1.05):
    q = float(np.quantile(scores, quantile))
    return max(q * margin, 1e-6)


class AdaptiveZDetector:
    """Multivariate RMS Z-score with optional sliding adaptive baseline tracking."""

    name = "AdaptiveZ"

    def __init__(self, quantile=0.99, margin=1.05, adaptive_alpha=0.0):
        self.quantile = quantile
        self.margin = margin
        self.adaptive_alpha = adaptive_alpha
        self.active_idx = None
        self.threshold = None

    def fit(self, Z_train, active_mask=None):
        self.active_idx = np.where(active_mask)[0] if active_mask is not None else np.arange(Z_train.shape[1])
        scores = self.score(Z_train)
        self.threshold = _calibrate_threshold(scores, self.quantile, self.margin)
        return self

    def score(self, Z):
        if len(self.active_idx) == 0:
            return np.zeros(Z.shape[0], dtype=float)
        Zs = Z[:, self.active_idx]
        if self.adaptive_alpha > 0.0:
            # Causal slow-adapting center over non-extreme shifts
            mu = np.zeros(Zs.shape[1], dtype=float)
            out = np.zeros(Zs.shape[0], dtype=float)
            for i in range(Zs.shape[0]):
                diff = Zs[i] - mu
                out[i] = float(np.sqrt(np.mean(diff ** 2)))
                mu = (1.0 - self.adaptive_alpha) * mu + self.adaptive_alpha * Zs[i]
            return out
        return np.sqrt(np.mean(Zs ** 2, axis=1))

    def predict(self, Z):
        s = self.score(Z)
        return (s > self.threshold).astype(int), s


class EWMADetector:
    """Multivariate Exponentially Weighted Moving Average control detector."""

    name = "EWMA"

    def __init__(self, lam=0.25, quantile=0.99, margin=1.05):
        self.lam = lam
        self.quantile = quantile
        self.margin = margin
        self.active_idx = None
        self.threshold = None

    def fit(self, Z_train, active_mask=None):
        self.active_idx = np.where(active_mask)[0] if active_mask is not None else np.arange(Z_train.shape[1])
        scores = self.score(Z_train)
        self.threshold = _calibrate_threshold(scores, self.quantile, self.margin)
        return self

    def score(self, Z):
        if len(self.active_idx) == 0:
            return np.zeros(Z.shape[0], dtype=float)
        Zs = Z[:, self.active_idx]
        n, d = Zs.shape
        E = np.zeros(d, dtype=float)
        out = np.zeros(n, dtype=float)
        for i in range(n):
            E = self.lam * Zs[i] + (1.0 - self.lam) * E
            out[i] = float(np.sqrt(np.mean(E ** 2)))
        return out

    def predict(self, Z):
        s = self.score(Z)
        return (s > self.threshold).astype(int), s


class CUSUMDetector:
    """Leaky one-sided envelope CUSUM on multivariate standardized RMS residual."""

    name = "CUSUM"

    def __init__(self, slack_k_sigma=0.75, decay=0.92, quantile=0.99, margin=1.10):
        self.slack_k_sigma = slack_k_sigma
        self.decay = decay
        self.quantile = quantile
        self.margin = margin
        self.active_idx = None
        self.ref_k = 0.0
        self.threshold = None

    def fit(self, Z_train, active_mask=None):
        self.active_idx = np.where(active_mask)[0] if active_mask is not None else np.arange(Z_train.shape[1])
        if len(self.active_idx) == 0:
            self.ref_k = 0.0
            self.threshold = 1e-6
            return self
        Zs = Z_train[:, self.active_idx]
        rms = np.sqrt(np.mean(Zs ** 2, axis=1))
        self.ref_k = float(np.mean(rms) + self.slack_k_sigma * np.std(rms))
        scores = self.score(Z_train)
        self.threshold = _calibrate_threshold(scores, self.quantile, self.margin)
        return self

    def score(self, Z):
        if len(self.active_idx) == 0:
            return np.zeros(Z.shape[0], dtype=float)
        Zs = Z[:, self.active_idx]
        rms = np.sqrt(np.mean(Zs ** 2, axis=1))
        S = 0.0
        out = np.zeros(len(rms), dtype=float)
        for i, r in enumerate(rms):
            S = max(0.0, self.decay * S + (float(r) - self.ref_k))
            out[i] = S
        return out

    def predict(self, Z):
        s = self.score(Z)
        return (s > self.threshold).astype(int), s


class PCADetector:
    """SVD-PCA detector combining Hotelling T^2 and Q-statistic (SPE)."""

    name = "PCA"

    def __init__(self, variance_ratio=0.90, quantile=0.99, margin=1.05):
        self.variance_ratio = variance_ratio
        self.quantile = quantile
        self.margin = margin
        self.active_idx = None
        self.components = None
        self.eigvals = None
        self.t2_scale = 1.0
        self.spe_scale = 1.0
        self.threshold = None

    def fit(self, Z_train, active_mask=None):
        self.active_idx = np.where(active_mask)[0] if active_mask is not None else np.arange(Z_train.shape[1])
        if len(self.active_idx) == 0:
            self.ref_k = 0.0
            self.threshold = 1e-6
            return self
        Zs = Z_train[:, self.active_idx]
        n, d = Zs.shape
        _, S, Vt = np.linalg.svd(Zs, full_matrices=False)
        eigvals = (S ** 2) / max(1, n - 1)
        total = float(np.sum(eigvals)) or 1.0
        cum = np.cumsum(eigvals) / total
        k = int(np.searchsorted(cum, self.variance_ratio) + 1)
        k = max(1, min(k, d - 1 if d > 1 else 1))
        self.components = Vt[:k]
        self.eigvals = np.maximum(eigvals[:k], 1e-4)

        t2, spe = self._raw_stats(Zs)
        self.t2_scale = max(float(np.median(t2)), 1e-3)
        self.spe_scale = max(float(np.median(spe)), 1e-3)
        scores = self.score(Z_train)
        self.threshold = _calibrate_threshold(scores, self.quantile, self.margin)
        return self

    def _raw_stats(self, Zs):
        proj = Zs @ self.components.T
        t2 = np.sum((proj ** 2) / self.eigvals, axis=1)
        recon = proj @ self.components
        spe = np.sum((Zs - recon) ** 2, axis=1)
        return t2, spe

    def score(self, Z):
        if len(self.active_idx) == 0:
            return np.zeros(Z.shape[0], dtype=float)
        Zs = Z[:, self.active_idx]
        t2, spe = self._raw_stats(Zs)
        return 0.5 * (t2 / self.t2_scale) + 0.5 * (spe / self.spe_scale)

    def predict(self, Z):
        s = self.score(Z)
        return (s > self.threshold).astype(int), s


def _c_factor(n):
    if n <= 1:
        return 0.0
    if n == 2:
        return 1.0
    return 2.0 * (math.log(n - 1) + 0.5772156649) - (2.0 * (n - 1) / n)


class _IsoNode:
    __slots__ = ("feat", "split", "left", "right", "size")

    def __init__(self, feat=None, split=None, left=None, right=None, size=0):
        self.feat = feat
        self.split = split
        self.left = left
        self.right = right
        self.size = size


class IsolationForestDetector:
    """Lightweight deterministic numpy Isolation Forest (Liu et al. 2008)."""

    name = "IsolationForest"

    def __init__(self, n_trees=100, max_samples=256, seed=42, quantile=0.99, margin=1.02):
        self.n_trees = n_trees
        self.max_samples = max_samples
        self.seed = seed
        self.quantile = quantile
        self.margin = margin
        self.active_idx = None
        self.trees = []
        self.sample_size = 0
        self.threshold = None

    def _build_tree(self, X, depth, max_depth, rng):
        n, d = X.shape
        if depth >= max_depth or n <= 1:
            return _IsoNode(size=n)
        mins = np.min(X, axis=0)
        maxs = np.max(X, axis=0)
        valid_feats = np.where((maxs - mins) > 1e-9)[0]
        if len(valid_feats) == 0:
            return _IsoNode(size=n)
        feat = int(rng.choice(valid_feats))
        split = float(rng.uniform(mins[feat], maxs[feat]))
        left_mask = X[:, feat] < split
        return _IsoNode(
            feat=feat,
            split=split,
            left=self._build_tree(X[left_mask], depth + 1, max_depth, rng),
            right=self._build_tree(X[~left_mask], depth + 1, max_depth, rng),
        )

    def _path_len(self, x, node, depth):
        if node.left is None and node.right is None:
            return depth + _c_factor(node.size)
        if x[node.feat] < node.split:
            return self._path_len(x, node.left, depth + 1)
        return self._path_len(x, node.right, depth + 1)

    def fit(self, Z_train, active_mask=None):
        self.active_idx = np.where(active_mask)[0] if active_mask is not None else np.arange(Z_train.shape[1])
        if len(self.active_idx) == 0:
            self.ref_k = 0.0
            self.threshold = 1e-6
            return self
        Zs = Z_train[:, self.active_idx]
        rng = np.random.default_rng(self.seed)
        n = Zs.shape[0]
        self.sample_size = min(self.max_samples, n)
        max_depth = int(math.ceil(math.log2(max(2, self.sample_size))))
        self.trees = []
        for _ in range(self.n_trees):
            idx = rng.choice(n, size=self.sample_size, replace=False)
            self.trees.append(self._build_tree(Zs[idx], 0, max_depth, rng))
        scores = self.score(Z_train)
        self.threshold = _calibrate_threshold(scores, self.quantile, self.margin)
        return self

    def score(self, Z):
        if len(self.active_idx) == 0:
            return np.zeros(Z.shape[0], dtype=float)
        Zs = Z[:, self.active_idx]
        c_norm = _c_factor(self.sample_size) or 1.0
        out = np.zeros(Zs.shape[0], dtype=float)
        for i in range(Zs.shape[0]):
            avg_h = sum(self._path_len(Zs[i], tree, 0) for tree in self.trees) / len(self.trees)
            out[i] = 2.0 ** (-avg_h / c_norm)
        return out

    def predict(self, Z):
        s = self.score(Z)
        return (s > self.threshold).astype(int), s


def make_all_detectors():
    return [
        AdaptiveZDetector(quantile=0.99, margin=1.05, adaptive_alpha=0.0),
        AdaptiveZDetector(quantile=0.99, margin=1.05, adaptive_alpha=0.05),
        EWMADetector(lam=0.25, quantile=0.99, margin=1.05),
        CUSUMDetector(slack_k_sigma=0.75, decay=0.92, quantile=0.99, margin=1.10),
        PCADetector(variance_ratio=0.90, quantile=0.99, margin=1.05),
        IsolationForestDetector(n_trees=100, max_samples=256, seed=42, quantile=0.99, margin=1.02),
    ]
