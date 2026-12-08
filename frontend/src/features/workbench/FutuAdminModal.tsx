import { useQuery, useQueryClient } from "@tanstack/react-query";
import { useEffect, useState } from "react";
import { api } from "../../api/client";
import { formatDateTimeEt } from "../../lib/time";
import type {
  AdminFutuStatus,
  AdminFutuTestResult,
  AdminSourcesStatus,
  AdminTokenConfig,
  QuoteSourceName,
} from "./types";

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
            上次检查：{formatDateTimeEt(data.checked_at)}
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
            <option value="bar_end">K 线结束时间（bar_end，WebAPI 5 分钟）</option>
            <option value="bar_start">K 线开始时间（bar_start）</option>
          </select>
        </label>
      </div>

      {config.updated_at ? (
        <p className="subline">
          最近更新：{formatDateTimeEt(config.updated_at)}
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

const SOURCE_LABEL: Record<QuoteSourceName, string> = {
  futu: "富途",
  massive: "Massive",
  tiingo: "Tiingo",
};

function moveItem(items: QuoteSourceName[], index: number, direction: -1 | 1) {
  const next = index + direction;
  if (next < 0 || next >= items.length) return items;
  const copy = items.slice();
  const [item] = copy.splice(index, 1);
  copy.splice(next, 0, item);
  return copy;
}

function PolicyForm({
  data,
  onUpdated,
}: {
  data: AdminSourcesStatus;
  onUpdated: (next: AdminSourcesStatus) => void;
}) {
  const [order, setOrder] = useState(data.priority);
  const [enabled, setEnabled] = useState(data.enabled);
  const [saving, setSaving] = useState(false);
  const [feedback, setFeedback] = useState<{
    tone: "ok" | "error";
    text: string;
  } | null>(null);

  async function handleSave() {
    setSaving(true);
    setFeedback(null);
    try {
      const updated = await api<AdminSourcesStatus>(
        "/api/admin/sources/policy",
        {
          method: "PUT",
          body: JSON.stringify({ priority: order, enabled }),
        },
      );
      setFeedback({
        tone: "ok",
        text: "复合顺序已保存，下一次拉行情会按新顺序补齐缺口。",
      });
      onUpdated(updated);
    } catch (error) {
      setFeedback({
        tone: "error",
        text: error instanceof Error ? error.message : "保存顺序失败",
      });
    } finally {
      setSaving(false);
    }
  }

  return (
    <form
      className="modal-form"
      onSubmit={(event) => {
        event.preventDefault();
        void handleSave();
      }}
    >
      <p className="subline">
        回测按从上到下的顺序取数。前面的源已经覆盖的 K
        线会保留，后面的源只补缺的交易日。前复权日 K 使用富途或 Tiingo
        复权价；Massive 只有拆股调整，只参与不复权。5 分钟前复权只走富途。
      </p>
      <ol className="source-order">
        {order.map((name, index) => {
          const connection = data.connections[name];
          return (
            <li key={name}>
              <label className="checkbox-inline">
                <input
                  type="checkbox"
                  checked={enabled[name]}
                  aria-label={`${SOURCE_LABEL[name]}参与复合`}
                  onChange={(event) =>
                    setEnabled({ ...enabled, [name]: event.target.checked })
                  }
                />
                <span>{SOURCE_LABEL[name]}</span>
              </label>
              <span className={`tag ${connection.connected ? "ok" : ""}`}>
                {connection.connected
                  ? "在线"
                  : connection.status === "off"
                    ? "未启用"
                    : "离线"}
              </span>
              <span className="toolbar">
                <button
                  type="button"
                  className="btn-small"
                  disabled={index === 0}
                  onClick={() => setOrder(moveItem(order, index, -1))}
                >
                  上移
                </button>
                <button
                  type="button"
                  className="btn-small"
                  disabled={index === order.length - 1}
                  onClick={() => setOrder(moveItem(order, index, 1))}
                >
                  下移
                </button>
              </span>
            </li>
          );
        })}
      </ol>
      {data.policy_source === "database" && data.updated_at ? (
        <p className="subline">
          最近更新：{formatDateTimeEt(data.updated_at)}
          {data.updated_by ? ` · 操作人 ${data.updated_by}` : ""}
        </p>
      ) : (
        <p className="subline">
          当前顺序来自环境变量或默认值：富途、Massive、Tiingo。
        </p>
      )}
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
        <span />
        <button type="submit" className="primary" disabled={saving}>
          {saving ? "保存中…" : "保存顺序"}
        </button>
      </div>
    </form>
  );
}

function TokenSourceForm({
  kind,
  config,
  onUpdated,
}: {
  kind: "massive" | "tiingo";
  config: AdminTokenConfig;
  onUpdated: (next: AdminSourcesStatus) => void;
}) {
  const label = kind === "massive" ? "Massive" : "Tiingo";
  const [apiBase, setApiBase] = useState(config.api_base);
  const [apiKey, setApiKey] = useState("");
  const [clearKey, setClearKey] = useState(false);
  const [rateLimit, setRateLimit] = useState(config.rate_limit);
  const [saving, setSaving] = useState(false);
  const [testing, setTesting] = useState(false);
  const [resetting, setResetting] = useState(false);
  const [feedback, setFeedback] = useState<{
    tone: "ok" | "error";
    text: string;
  } | null>(null);
  const rateName = kind === "massive" ? "每分钟限频" : "每小时限频";
  const rateMax = kind === "massive" ? 300 : 20000;

  async function handleTest() {
    setTesting(true);
    setFeedback(null);
    try {
      const result = await api<AdminFutuTestResult>(
        `/api/admin/sources/${kind}/test`,
        {
          method: "POST",
          body: JSON.stringify({
            api_base: apiBase.trim() || null,
            api_key: apiKey.trim() || null,
            clear_api_key: clearKey,
            rate_limit: rateLimit,
          }),
        },
      );
      setFeedback({ tone: result.ok ? "ok" : "error", text: result.message });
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
      const body =
        kind === "massive"
          ? {
              api_base: apiBase.trim(),
              api_key: apiKey.trim() || null,
              clear_api_key: clearKey,
              rate_limit_per_minute: rateLimit,
            }
          : {
              api_base: apiBase.trim(),
              api_key: apiKey.trim() || null,
              clear_api_key: clearKey,
              rate_limit_per_hour: rateLimit,
            };
      const updated = await api<AdminSourcesStatus>(
        `/api/admin/sources/${kind}`,
        {
          method: "PUT",
          body: JSON.stringify(body),
        },
      );
      setApiKey("");
      setClearKey(false);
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
      const updated = await api<AdminSourcesStatus>(
        `/api/admin/sources/${kind}`,
        {
          method: "DELETE",
        },
      );
      setApiKey("");
      setClearKey(false);
      setFeedback({ tone: "ok", text: "已恢复为环境变量默认配置。" });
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
      <p className="subline">
        {kind === "massive"
          ? "Massive 提供不复权的日 K 和 5 分钟。免费档大约覆盖滚动两年，当天数据要到美东 20:15 之后。"
          : "Tiingo 日 K 用复权价作为前复权，原始价作为不复权。5 分钟没有分红复权，只参与不复权。"}
      </p>
      <label className="field">
        API 地址
        <input
          aria-label={`${label} API 地址`}
          value={apiBase}
          onChange={(event) => setApiBase(event.target.value)}
        />
      </label>
      <label className="field">
        <span className="field-head">
          <span>{kind === "massive" ? "API Key" : "API Token"}</span>
          <em>
            {config.has_api_key
              ? `当前 ${config.api_key_masked}，留空保留`
              : "未配置"}
          </em>
        </span>
        <input
          aria-label={`${label} 密钥`}
          autoComplete="off"
          value={apiKey}
          onChange={(event) => {
            setApiKey(event.target.value);
            if (event.target.value.trim()) setClearKey(false);
          }}
          placeholder={
            config.has_api_key
              ? `${config.api_key_masked}（留空保持不变）`
              : kind === "massive"
                ? "填写 Massive API Key"
                : "填写 Tiingo API Token"
          }
        />
        {config.has_api_key ? (
          <label className="checkbox-inline">
            <input
              type="checkbox"
              checked={clearKey}
              onChange={(event) => {
                setClearKey(event.target.checked);
                if (event.target.checked) setApiKey("");
              }}
            />
            <span>保存时清除已保存的密钥</span>
          </label>
        ) : null}
      </label>
      <label className="field">
        <span className="field-head">
          <span>{rateName}</span>
          <em>1–{rateMax}</em>
        </span>
        <input
          aria-label={`${label} ${rateName}`}
          type="number"
          min={1}
          max={rateMax}
          value={rateLimit}
          onChange={(event) => setRateLimit(Number(event.target.value))}
        />
      </label>
      <p className="subline">
        来源：{config.source === "database" ? "网页后台" : "环境变量"}
        {config.updated_at
          ? ` · 最近更新 ${formatDateTimeEt(config.updated_at)}`
          : ""}
        {config.updated_by ? ` · ${config.updated_by}` : ""}
      </p>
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
        <button type="submit" className="primary" disabled={busy}>
          {saving ? "保存中…" : "保存配置"}
        </button>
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
  const [tab, setTab] = useState<"mix" | QuoteSourceName>("mix");
  const status = useQuery({
    queryKey: ["admin-futu"],
    queryFn: () => api<AdminFutuStatus>("/api/admin/futu"),
    enabled: open,
  });
  const sources = useQuery({
    queryKey: ["admin-sources"],
    queryFn: () => api<AdminSourcesStatus>("/api/admin/sources"),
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
            <h2 id="futu-admin-title">行情源</h2>
            <p className="subline">
              富途、Massive 和 Tiingo
              组成一条在线行情。密钥保存在数据库后热更新，无需重启。富途私钥加密保存且不回显。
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

        <div className="source-tabs" role="tablist" aria-label="行情源分类">
          {(
            [
              ["mix", "复合"],
              ["futu", "富途"],
              ["massive", "Massive"],
              ["tiingo", "Tiingo"],
            ] as const
          ).map(([id, label]) => (
            <button
              key={id}
              type="button"
              role="tab"
              aria-selected={tab === id}
              className={tab === id ? "active" : ""}
              onClick={() => setTab(id)}
            >
              {label}
            </button>
          ))}
        </div>

        {tab === "futu" ? (
          status.isPending ? (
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
                void queryClient.invalidateQueries({
                  queryKey: ["admin-futu"],
                });
                void queryClient.invalidateQueries({
                  queryKey: ["admin-sources"],
                });
                void queryClient.invalidateQueries({ queryKey: ["health"] });
              }}
            />
          )
        ) : sources.isPending ? (
          <p className="muted" role="status">
            正在加载行情源…
          </p>
        ) : sources.isError ? (
          <div className="error-card" role="alert">
            <strong>
              {sources.error instanceof Error
                ? sources.error.message
                : "加载行情源失败"}
            </strong>
          </div>
        ) : tab === "mix" ? (
          <PolicyForm
            data={sources.data}
            onUpdated={(next) => {
              queryClient.setQueryData(["admin-sources"], next);
              void queryClient.invalidateQueries({ queryKey: ["health"] });
            }}
          />
        ) : (
          <TokenSourceForm
            key={tab}
            kind={tab}
            config={sources.data[tab]}
            onUpdated={(next) => {
              queryClient.setQueryData(["admin-sources"], next);
              void queryClient.invalidateQueries({ queryKey: ["health"] });
            }}
          />
        )}
      </div>
    </div>
  );
}
