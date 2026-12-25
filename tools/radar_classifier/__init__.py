"""
Stage B: Vision-Supervised Probabilistic Radar Track Classifier & Noise Rejection (Plan #138).

Offline data-science pipeline (`tools/radar_classifier/`):
  - `feature_extractor.py` : 42-feature extractor spanning Families A-G (C++17-mirrorable)
  - `dataset_builder.py`   : Occlusion-aware & FOV-aware YOLO26 Vision auto-labeler
  - `eda_feature_audit.py` : Feature importance, collinearity & cross-DSP drift audit
  - `train_classifier.py`  : Session-grouped CV training (Naive Bayes, LogReg, Shallow GBDT)
  - `yolo_self_validator.py`: Per-session YOLO self-validation scorecard
"""
