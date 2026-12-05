# CSI Forecasting in Studio

1. Select **Reference presets → CSI Forecasting (synthetic)**.
2. Choose the horizon (in steps) and click **Generate CSI dataset**. It attaches the numeric dataset and configures the existing standalone **ML Predictor** for Ridge, not a separate trainer.
3. Click **Train model**. In Research results, compare **CSI NMSE** with **persistence NMSE** (the last observed complex CSI). Lower is better. Positive **CSI gain dB** means Ridge's error is lower.
4. Use **Export CSI CSV** and re-import it via **Import CSV** into the same preset to reproduce the train/evaluate flow. Retain `trajectory_id` as the group column. Use **Use trained model** to attach the frozen model before running predictions.

![CSI Forecasting results after exporting and reimporting the CSV](studio/ml/06-csi-forecast.jpg)

The default produces **1,376 rows** from **32 independent synthetic trajectories**. Each row has causal I/Q lag features and the clean future I/Q target. The default group-disjoint split has **24 train and 8 test trajectories** (1,032 and 344 rows; zero trajectory overlap). With seed 42 and horizon 2, the browser CSV round trip gives normalized MSE **0.11239** for Ridge versus **0.27526** for persistence (**3.89 dB** lower error). Both scores use the same held-out windows and target energy. Preprocessing fits only the training trajectories.

This is a normalized complex-channel teaching fixture, not measured CSI, a LightRIS/SimRIS temporal channel, or a reproduction of the [CNN+AR paper](https://arxiv.org/abs/2406.07387). No RF hardware is driven. The separate 17-reference catalogue is unchanged.

For programmatic access, POST `{"action":"csi-dataset","settings":{"seed":42},"csi":{"horizon":2}}` to `/studio/api/run`. The response's `artifacts.dataset` is a `waveflow-ml-v1` dataset and `artifacts.predictor_config` is ready for the ML Predictor node. The Studio CLI API also accepts the argument-free command `csi-dataset` and returns the dataset artifact with its summary.
