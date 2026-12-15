"""Machine-learning fraud model.

- feature_pipeline: turns features into the model's input vector (shared by training and API)
- predict: loads the trained model and scores one transaction (used by the API)
- preprocessing, train, evaluate: offline training only (need pandas)
"""
