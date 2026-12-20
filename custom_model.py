"""
custom_model.py - SmartNet Diagnostic
Modele propre : feature engineering reseau + ensemble empile (stacking)
RandomForest + ExtraTrees + HistGradientBoosting + SVM -> meta-modele LogisticRegression.
Les hyperparametres de RF et HGB sont optimises par RandomizedSearchCV.
"""
import numpy as np
import pandas as pd
from sklearn.ensemble import (ExtraTreesClassifier, HistGradientBoostingClassifier,
                              RandomForestClassifier, StackingClassifier)
from sklearn.calibration import CalibratedClassifierCV
from sklearn.linear_model import LogisticRegression
from sklearn.model_selection import RandomizedSearchCV, StratifiedKFold
from sklearn.pipeline import Pipeline, make_pipeline
from sklearn.preprocessing import FunctionTransformer, StandardScaler
from sklearn.svm import SVC


def add_features(X):
    """Variables derivees qui separent mieux les pannes."""
    X = pd.DataFrame(X).copy()
    X["log_rtt_avg"] = np.log1p(X["rtt_avg"])
    X["log_rtt_max"] = np.log1p(X["rtt_max"])
    X["rtt_spread"] = X["rtt_max"] - X["rtt_min"]
    X["jitter_ratio"] = X["rtt_mdev"] / (X["rtt_avg"] + 1e-3)
    X["tput_ratio"] = X["tput_mbps"] / 10.0          # lien nominal 10 Mbit/s
    X["retrans_per_mbps"] = X["retrans"] / (X["tput_mbps"] + 1.0)
    X["dns_slow"] = (X["dns_ms"] > 200).astype(int)
    X["unreachable"] = ((X["ping_loss"] >= 100) | (X["hops_reached"] <= 1)).astype(int)
    return X


def _fe():
    return FunctionTransformer(add_features, validate=False)


def tune(Xtr, ytr, n_iter=20, seed=42):
    """Optimise RF et HGB (macro-F1, validation croisee 5 plis)."""
    cv = StratifiedKFold(5, shuffle=True, random_state=seed)
    rf = Pipeline([("fe", _fe()), ("m", RandomForestClassifier(n_estimators=300, random_state=seed, n_jobs=-1))])
    hgb = Pipeline([("fe", _fe()), ("m", HistGradientBoostingClassifier(random_state=seed))])
    rf_s = RandomizedSearchCV(rf, {
        "m__max_depth": [None, 8, 12, 20],
        "m__min_samples_leaf": [1, 2, 4],
        "m__max_features": ["sqrt", "log2", 0.5],
    }, n_iter=n_iter, cv=cv, scoring="f1_macro", random_state=seed, n_jobs=-1).fit(Xtr, ytr)
    hgb_s = RandomizedSearchCV(hgb, {
        "m__learning_rate": [0.03, 0.05, 0.1, 0.2],
        "m__max_depth": [None, 4, 6, 8],
        "m__max_leaf_nodes": [15, 31, 63],
        "m__l2_regularization": [0.0, 0.1, 1.0],
    }, n_iter=n_iter, cv=cv, scoring="f1_macro", random_state=seed, n_jobs=-1).fit(Xtr, ytr)
    strip = lambda d: {k.replace("m__", ""): v for k, v in d.items()}
    return strip(rf_s.best_params_), strip(hgb_s.best_params_)


def build_model(rf_params=None, hgb_params=None, seed=42):
    rf = RandomForestClassifier(**{"n_estimators": 400, "random_state": seed, "n_jobs": -1, **(rf_params or {})})
    et = ExtraTreesClassifier(n_estimators=400, random_state=seed, n_jobs=-1)
    hgb = HistGradientBoostingClassifier(**{"random_state": seed, **(hgb_params or {})})
    svm = make_pipeline(StandardScaler(), CalibratedClassifierCV(SVC(C=10, gamma="scale"), ensemble=False))
    stack = StackingClassifier(
        estimators=[("rf", rf), ("et", et), ("hgb", hgb), ("svm", svm)],
        final_estimator=LogisticRegression(max_iter=3000),
        stack_method="predict_proba", cv=5, n_jobs=-1)
    return Pipeline([("fe", _fe()), ("stack", stack)])
