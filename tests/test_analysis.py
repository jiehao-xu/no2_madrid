import importlib.util
import unittest

import pandas as pd

from no2_madrid.features.engineering import build_features
from test_features import fixture


@unittest.skipUnless(importlib.util.find_spec("statsmodels") and importlib.util.find_spec("matplotlib"),
                     "Instala uv sync --group analysis para las pruebas de EDA")
class AnalysisTests(unittest.TestCase):
    def test_baselines_never_read_future_observations(self):
        from no2_madrid.modeling.baselines import validation_baselines
        source = fixture()
        engineered = build_features(source)
        baselines = validation_baselines(source, engineered)
        # Serie creciente en una unidad por hora: los errores son distancias exactas.
        errors = baselines.set_index("baseline").mae
        self.assertEqual(errors["Persistencia t-delay"], 25)
        self.assertEqual(errors["Estacional 48h"], 48)
        self.assertEqual(errors["Estacional 168h"], 168)
        self.assertNotIn("Estacional 24h", errors.index)
        self.assertEqual(baselines.n.nunique(), 1)

    def test_target_missing_runs_are_not_compacted(self):
        from no2_madrid.analysis.eda import missing_run
        self.assertEqual(missing_run(pd.Series([1., None, None, 2., None, 3.])), 2)
        self.assertEqual(missing_run(pd.Series([1., 2.])), 0)


if __name__ == "__main__":
    unittest.main()
