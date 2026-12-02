-- eeeyse 0008：团队群聊（用户与各 Agent）。记录只存本机，用户可清空。
CREATE TABLE chat_thread (
  id         INTEGER PRIMARY KEY,
  title      TEXT NOT NULL,
  created_at TEXT NOT NULL
);

CREATE TABLE chat_message (
  id         INTEGER PRIMARY KEY,
  thread_id  INTEGER NOT NULL REFERENCES chat_thread(id),
  at         TEXT NOT NULL,
  sender     TEXT NOT NULL,                 -- user / 角色 id
  text       TEXT NOT NULL DEFAULT '',      -- 纯文本摘要（用于上下文与搜索）
  blocks     TEXT,                          -- 生成式 UI 组件（JSON 数组）
  mentions   TEXT,                          -- 用户 @ 的角色（JSON 数组）
  meta       TEXT                           -- 模型、延迟、token 等（JSON）
);
CREATE INDEX ix_chat_message_thread ON chat_message(thread_id, id);
