from sklearn.linear_model import Ridge
from sklearn.ensemble import HistGradientBoostingRegressor
from sklearn.preprocessing import StandardScaler
from sklearn.pipeline import Pipeline
from sklearn.impute import SimpleImputer

from xgboost import XGBRegressor


def get_model(model_name, **parameters):

    if model_name == "ridge":

        estimator = Ridge(alpha=1.0)
        estimator.set_params(**parameters)
        return Pipeline([
            ("imputer", SimpleImputer(strategy="median", keep_empty_features=True)),
            ("scaler", StandardScaler()),
            ("model", estimator)
        ])

    elif model_name == "histgradient":

        estimator = HistGradientBoostingRegressor(
            loss="squared_error",
            learning_rate=0.05,
            max_iter=500,
            max_depth=6,
            max_leaf_nodes=31,
            min_samples_leaf=20,
            l2_regularization=1.0,
            early_stopping=False,
            random_state=42
        )

    elif model_name == "xgboost":

        estimator = XGBRegressor(
            objective="reg:squarederror",
            tree_method="hist",
            n_estimators=500,
            learning_rate=0.05,
            max_depth=6,
            min_child_weight=5,
            subsample=0.8,
            colsample_bytree=0.8,
            reg_alpha=0.1,
            reg_lambda=1.0,
            random_state=42,
            n_jobs=4,
            eval_metric="mae"
        )

    else:

        raise ValueError(
            f"Modelo no reconocido: {model_name}"
        )

    estimator.set_params(**parameters)
    return Pipeline([
        ("imputer", SimpleImputer(strategy="median", keep_empty_features=True)),
        ("model", estimator),
    ])
