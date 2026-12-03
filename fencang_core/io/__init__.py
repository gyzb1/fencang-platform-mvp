"""
文件适配层：把磁盘上的数据组装成 core 的结构。core 的计算模块不 import 本包。

  seed.py      业务配置：config/seed/*.json + 业务表格（起分量、生产周期）
  v4_cache.py  模型产物：初始模型 models/initial 与平台训练的产物包（同一结构）
  master.py    运行时数据：童装清单、库存快照
"""
