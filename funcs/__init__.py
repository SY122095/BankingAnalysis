"""
汎用データ分析パッケージ

modules:
    data_loader       : データ読み込み・保存
    preprocessing     : データ前処理・クリーニング
    feature_engineering: 特徴量エンジニアリング
    model             : モデル構築・評価
    visualization     : 可視化
"""

__version__ = '1.0.0'

from . import data_loader
from . import preprocessing
from . import feature_engineering
from . import model
from . import visualization
