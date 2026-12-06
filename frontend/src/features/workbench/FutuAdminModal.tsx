import { useQuery, useQueryClient } from "@tanstack/react-query";
import { useEffect, useState } from "react";
import { api } from "../../api/client";
import { formatDateTimeEt } from "../../lib/time";
import type { AdminFutuStatus, AdminFutuTestResult } from "./types";

function keySourceLabel(
  source: AdminFutuStatus["config"]["private_key_source"],
): string {
  switch (source) {
    case "database":
      return "已加密保存在数据库";
    case "env_file":
      return "来自环境变量文件";
    case "env_inline":
      return "来自环境变量";
    default:
      return "未配置";
  }
}

function FutuAdminForm({
  data,
  onClose,
  onUpdated,
}: {
  data: AdminFutuStatus;
  onClose: () => void;
  onUpdated: (next: AdminFutuStatus) => void;
}) {
  const { config } = data;
  const [apiBase, setApiBase] = useState(config.api_base);
  const [apiKey, setApiKey] = useState("");
  const [signAlg, setSignAlg] = useState<"Ed25519" | "RSA-SHA256">(
    config.sign_alg,
  );
  const [privateKeyPem, setPrivateKeyPem] = useState("");
  const [clearPrivateKey, setClearPrivateKey] = useState(false);
  const [rateLimit, setRateLimit] = useState(config.rate_limit_per_30s);
  const [timeSemantics, setTimeSemantics] = useState<"bar_start" | "bar_end">(
    config.time_key_semantics,
  );
  const [saving, setSaving] = useState(false);
  const [testing, setTesting] = useState(false);
  const [resetting, setResetting] = useState(false);
  const [feedback, setFeedback] = useState<{
    tone: "ok" | "error";
    text: string;
  } | null>(null);

  async function handlePemFile(file: File) {
    const text = await file.text();
    setPrivateKeyPem(text.trim());
    setClearPrivateKey(false);
    setFeedback({ tone: "ok", text: `已载入私钥文件 ${file.name}` });
  }

  async function handleTest() {
    setTesting(true);
    setFeedback(null);
    try {
      const result = await api<AdminFutuTestResult>("/api/admin/futu/test", {
        method: "POST",
        body: JSON.stringify({
          api_base: apiBase.trim() || null,
          api_key: apiKey.trim() || null,
          private_key_pem: privateKeyPem.trim() || null,
          clear_private_key: clearPrivateKey,
          sign_alg: signAlg,
          rate_limit_per_30s: rateLimit,
        }),
      });
      setFeedback({
        tone: result.ok ? "ok" : "error",
        text: result.message,
      });
      if (result.ok) {
        onUpdated(data);
      }
    } catch (error) {
      setFeedback({
        tone: "error",
        text: error instanceof Error ? error.message : "连接测试失败",
      });
    } finally {
      setTesting(false);
    }
  }

  async function handleSave() {
    setSaving(true);
    setFeedback(null);
    try {
      const updated = await api<AdminFutuStatus>("/api/admin/futu/config", {
        method: "PUT",
        body: JSON.stringify({
          api_base: apiBase.trim(),
          api_key: apiKey.trim() || null,
          private_key_pem: privateKeyPem.trim() || null,
          clear_private_key: clearPrivateKey,
          sign_alg: signAlg,
          rate_limit_per_30s: rateLimit,
          time_key_semantics: timeSemantics,
        }),
      });
      setApiKey("");
      setPrivateKeyPem("");
      setClearPrivateKey(false);
      setFeedback({
        tone: "ok",
        text: "配置已保存，API 与 Worker 将自动热更新。",
      });
      onUpdated(updated);
    } catch (error) {
      setFeedback({
        tone: "error",
        text: error instanceof Error ? error.message : "保存配置失败",
      });
    } finally {
      setSaving(false);
    }
  }

  async function handleReset() {
    setResetting(true);
    setFeedback(null);
    try {
      const updated = await api<AdminFutuStatus>("/api/admin/futu/config", {
        method: "DELETE",
      });
      setApiKey("");
      setPrivateKeyPem("");
      setClearPrivateKey(false);
      setFeedback({
        tone: "ok",
        text: "已恢复为环境变量默认配置。",
      });
      onUpdated(updated);
    } catch (error) {
      setFeedback({
        tone: "error",
        text: error instanceof Error ? error.message : "恢复默认配置失败",
      });
    } finally {
      setResetting(false);
    }
  }

  const busy = saving || testing || resetting;

  return (
    <form
      className="modal-form"
      onSubmit={(event) => {
        event.preventDefault();
        void handleSave();
      }}
    >
      <div className="admin-status-strip">
        <span className={`sys-badge ${data.connected ? "ok" : "warn"}`}>
          <i className="dot" />
          富途 {data.connected ? "在线" : "离线"}
        </span>
        <span className="tag">
          来源：{config.source === "database" ? "网页后台" : "环境变量"}
        </span>
        <span className="subline">
          额度：
          {data.used_quota !== null && data.remaining_quota !== null
            ? `已用 ${data.used_quota} / 剩余 ${data.remaining_quota}`
            : "—"}
        </span>
        {data.checked_at ? (
          <span className="subline">
            上次检查：{formatDateTimeEt(data.checked_at)} ET
          </span>
        ) : null}
      </div>

      {data.detail ? (
        <div className="notice" role="note">
          {data.detail}
        </div>
      ) : null}

      {config.decrypt_error ? (
        <div className="error-card" role="alert">
          <strong>{config.decrypt_error}</strong>
        </div>
      ) : null}

      {!config.can_save_private_key ? (
        <div className="notice" role="note">
          服务端未配置至少 32 字节的 SESSION_SECRET 或
          CONFIG_ENCRYPTION_KEY，当前无法加密保存私钥。
        </div>
      ) : null}

      <label className="field">
        API 地址
        <input
          aria-label="富途 API 地址"
          value={apiBase}
          onChange={(event) => setApiBase(event.target.value)}
          placeholder="https://webapi.futunn.com"
        />
      </label>

      <div className="pair">
        <label className="field">
          <span className="field-head">
            <span>AppKey</span>
            <em>
              {config.has_api_key
                ? `当前 ${config.api_key_masked}，留空保留`
                : "未配置"}
            </em>
          </span>
          <input
            aria-label="富途 AppKey"
            autoComplete="off"
            value={apiKey}
            onChange={(event) => setApiKey(event.target.value)}
            placeholder={
              config.has_api_key
                ? `${config.api_key_masked}（留空保持不变）`
                : "填写开发者控制台 AppKey"
            }
          />
        </label>

        <label className="field">
          签名算法
          <select
            aria-label="富途签名算法"
            value={signAlg}
            onChange={(event) =>
              setSignAlg(event.target.value as "Ed25519" | "RSA-SHA256")
            }
          >
            <option value="Ed25519">Ed25519</option>
            <option value="RSA-SHA256">RSA-SHA256</option>
          </select>
        </label>
      </div>

      <div className="field">
        <div className="field-head">
          <label htmlFor="futu-private-key">私钥（PEM）</label>
          <div className="toolbar">
            <span className="tag">
              {keySourceLabel(config.private_key_source)}
            </span>
            <label className="btn-small btn-file-label">
              导入 .pem 文件
              <input
                type="file"
                accept=".pem,.key,.txt"
                hidden
                onChange={(event) => {
                  const file = event.target.files?.[0];
                  if (file) void handlePemFile(file);
                  event.target.value = "";
                }}
              />
            </label>
          </div>
        </div>
        <textarea
          id="futu-private-key"
          aria-label="富途私钥 PEM"
          className="pem-textarea"
          rows={4}
          spellCheck={false}
          value={privateKeyPem}
          onChange={(event) => {
            setPrivateKeyPem(event.target.value);
            if (event.target.value.trim()) setClearPrivateKey(false);
          }}
          placeholder={
            config.has_private_key
              ? "已配置私钥（出于安全不回显）。留空保持不变，粘贴新 PEM 或导入文件可替换。"
              : "-----BEGIN PRIVATE KEY-----\n...\n-----END PRIVATE KEY-----"
          }
        />
        {config.has_private_key ? (
          <label className="checkbox-inline">
            <input
              type="checkbox"
              checked={clearPrivateKey}
              onChange={(event) => {
                setClearPrivateKey(event.target.checked);
                if (event.target.checked) setPrivateKeyPem("");
              }}
            />
            <span>保存时清除已保存的私钥</span>
          </label>
        ) : null}
      </div>

      <div className="pair">
        <label className="field">
          <span className="field-head">
            <span>30 秒限频</span>
            <em>1–100 次</em>
          </span>
          <input
            aria-label="富途 30 秒限频"
            type="number"
            min={1}
            max={100}
            value={rateLimit}
            onChange={(event) => setRateLimit(Number(event.target.value))}
          />
        </label>

        <label className="field">
          K 线时间语义
          <select
            aria-label="富途 K 线时间语义"
            value={timeSemantics}
            onChange={(event) =>
              setTimeSemantics(event.target.value as "bar_start" | "bar_end")
            }
          >
            <option value="bar_start">K 线开始时间（bar_start）</option>
            <option value="bar_end">K 线结束时间（bar_end）</option>
          </select>
        </label>
      </div>

      {config.updated_at ? (
        <p className="subline">
          最近更新：{formatDateTimeEt(config.updated_at)} ET
          {config.updated_by ? ` · 操作人 ${config.updated_by}` : ""}
        </p>
      ) : null}

      {feedback ? (
        <div
          className={
            feedback.tone === "ok" ? "admin-feedback ok" : "error-card"
          }
          role={feedback.tone === "ok" ? "status" : "alert"}
        >
          {feedback.text}
        </div>
      ) : null}

      <div className="modal-actions">
        <div className="toolbar">
          <button
            type="button"
            disabled={busy}
            onClick={() => void handleTest()}
          >
            {testing ? "测试中…" : "测试连接"}
          </button>
          {config.source === "database" ? (
            <button
              type="button"
              className="btn-danger"
              disabled={busy}
              onClick={() => void handleReset()}
            >
              {resetting ? "恢复中…" : "恢复环境变量默认"}
            </button>
          ) : null}
        </div>
        <div className="toolbar">
          <button type="button" disabled={busy} onClick={onClose}>
            关闭
          </button>
          <button type="submit" className="primary" disabled={busy}>
            {saving ? "保存中…" : "保存配置"}
          </button>
        </div>
      </div>
    </form>
  );
}

export function FutuAdminModal({
  open,
  onClose,
}: {
  open: boolean;
  onClose: () => void;
}) {
  const queryClient = useQueryClient();
  const status = useQuery({
    queryKey: ["admin-futu"],
    queryFn: () => api<AdminFutuStatus>("/api/admin/futu"),
    enabled: open,
  });

  useEffect(() => {
    if (!open) return;
    function onKeyDown(event: KeyboardEvent) {
      if (event.key === "Escape") onClose();
    }
    window.addEventListener("keydown", onKeyDown);
    return () => window.removeEventListener("keydown", onKeyDown);
  }, [open, onClose]);

  if (!open) return null;

  const formKey = status.data
    ? `${status.data.config.source}|${status.data.config.updated_at ?? "env"}`
    : "loading";

  return (
    <div
      className="modal-backdrop"
      role="presentation"
      onMouseDown={(event) => {
        if (event.target === event.currentTarget) onClose();
      }}
    >
      <div
        className="panel modal-card"
        role="dialog"
        aria-modal="true"
        aria-labelledby="futu-admin-title"
      >
        <div className="panel-head">
          <div>
            <h2 id="futu-admin-title">富途 WebAPI 配置</h2>
            <p className="subline">
              私钥使用 AES-256-GCM 加密保存且永不回显；保存后 API 与 Worker
              自动生效，无需重启。
            </p>
          </div>
          <button
            type="button"
            className="btn-small"
            aria-label="关闭配置弹窗"
            onClick={onClose}
          >
            ✕
          </button>
        </div>

        {status.isPending ? (
          <p className="muted" role="status">
            正在加载富途配置…
          </p>
        ) : status.isError ? (
          <div className="error-card" role="alert">
            <strong>
              {status.error instanceof Error
                ? status.error.message
                : "加载富途配置失败"}
            </strong>
          </div>
        ) : (
          <FutuAdminForm
            key={formKey}
            data={status.data}
            onClose={onClose}
            onUpdated={(next) => {
              queryClient.setQueryData(["admin-futu"], next);
              void queryClient.invalidateQueries({ queryKey: ["admin-futu"] });
              void queryClient.invalidateQueries({ queryKey: ["health"] });
            }}
          />
        )}
      </div>
    </div>
  );
}
