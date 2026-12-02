-- eeeyse 0004：服务商的手动模型列表（接口不返回模型列表时，由用户手动添加支持的模型）
ALTER TABLE provider ADD COLUMN manual_models_json TEXT;
