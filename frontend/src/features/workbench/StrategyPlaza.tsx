import { useState, type FormEvent } from "react";
import {
  lockedPeriod,
  presetSummary,
  strategyDisplayName,
  strategyParams,
  suggestPresetName,
  validateStrategySetup,
  type SetupInput,
  type StrategySchema,
} from "../../lib/form";
import { formatPlazaParameterLines, type PlazaFilters } from "../../lib/plaza";
import { formatDateTimeEt } from "../../lib/time";
import type { PlazaListResponse, PlazaStrategyItem } from "./types";

const scopeOptions = [
  ["all", "全部策略"],
  ["mine", "我分享的"],
] as const;
const sortOptions = [
  ["recent", "最新发布"],
  ["popular", "最多添加"],
] as const;

function executionSummary(capital: number, fee: number, slippage: number) {
  return `资金 $${capital.toLocaleString("zh-CN")} · 费率 ${fee}bp · 滑点 ${slippage}bp`;
}

function PlazaCard({
  item,
  strategies,
  onImport,
  onLoad,
  onUnshare,
}: {
  item: PlazaStrategyItem;
  strategies: StrategySchema[];
  onImport: (item: PlazaStrategyItem) => Promise<void>;
  onLoad: (item: PlazaStrategyItem) => void;
  onUnshare: (id: string) => Promise<void>;
}) {
  const [pending, setPending] = useState(false);
  const definition = strategies.find(
    (strategy) => strategy.id === item.strategy_id,
  );
  const summary = presetSummary(definition, item.params);
  const lines = formatPlazaParameterLines(definition, item.params, strategies);

  async function runAction(action: () => Promise<void>) {
    setPending(true);
    try {
      await action();
    } finally {
      setPending(false);
    }
  }

  return (
    <article className="plaza-card" data-testid="plaza-card">
      <header className="plaza-card-head">
        <strong>{item.name}</strong>
        <div className="plaza-tags">
          <span className="tag num">{item.period}</span>
          <span className="tag">
            {strategyDisplayName(strategies, item.strategy_id)}
          </span>
          {item.is_mine ? (
            <span className="tag tag-accent">我分享的</span>
          ) : null}
          {item.imported_preset_id ? (
            <span className="tag tag-mint">已添加</span>
          ) : null}
        </div>
      </header>
      {summary ? <p className="plaza-summary">{summary}</p> : null}
      <p className="plaza-meta num">
        {executionSummary(item.capital, item.fee_bps, item.slippage_bps)}
      </p>
      {item.description ? (
        <p className="plaza-description">{item.description}</p>
      ) : null}
      <details className="plaza-params-detail">
        <summary>查看参数明细</summary>
        {lines.length ? (
          <ul>
            {lines.map((line, index) => (
              <li key={index}>{line}</li>
            ))}
          </ul>
        ) : (
          <p className="subline">暂无参数明细</p>
        )}
      </details>
      <footer className="plaza-card-footer">
        <div className="plaza-card-stats">
          <span>
            {item.author_name} · 已被添加 {item.imports_count} 次
          </span>
          {item.updated_at ? (
            <time dateTime={item.updated_at}>
              {formatDateTimeEt(item.updated_at)}
            </time>
          ) : null}
        </div>
        <div className="toolbar plaza-card-actions">
          <button
            type="button"
            className="btn-small primary"
            aria-label={`添加策略 ${item.name}`}
            disabled={pending || Boolean(item.imported_preset_id)}
            onClick={() => void runAction(() => onImport(item))}
          >
            {item.imported_preset_id ? "已在我的策略" : "添加到我的策略"}
          </button>
          <button
            type="button"
            className="btn-small"
            aria-label={`载入策略 ${item.name}`}
            onClick={() => onLoad(item)}
          >
            载入回测
          </button>
          {item.can_delete ? (
            <button
              type="button"
              className="btn-small btn-danger"
              aria-label={`取消分享 ${item.name}`}
              disabled={pending}
              onClick={() => void runAction(() => onUnshare(item.id))}
            >
              取消分享
            </button>
          ) : null}
        </div>
      </footer>
    </article>
  );
}

export function StrategyPlaza({
  form,
  strategies,
  initialDescription,
  filters,
  onFiltersChange,
  listing,
  loading,
  listError,
  message,
  onPublish,
  onImport,
  onLoad,
  onUnshare,
}: {
  form: SetupInput;
  strategies: StrategySchema[];
  initialDescription?: string | null;
  filters: PlazaFilters;
  onFiltersChange: (filters: PlazaFilters) => void;
  listing: PlazaListResponse | undefined;
  loading: boolean;
  listError: string | null;
  message: string;
  onPublish: (name: string, description: string) => Promise<boolean>;
  onImport: (item: PlazaStrategyItem) => Promise<void>;
  onLoad: (item: PlazaStrategyItem) => void;
  onUnshare: (id: string) => Promise<void>;
}) {
  const [publishOpen, setPublishOpen] = useState(false);
  const [name, setName] = useState("");
  const [description, setDescription] = useState("");
  const [publishing, setPublishing] = useState(false);
  const activeStrategy = strategies.find((item) => item.id === form.strategyId);
  const period = lockedPeriod(activeStrategy, form.period);
  const params = strategyParams(form, activeStrategy);
  const validation = publishOpen
    ? validateStrategySetup(form, activeStrategy)
    : null;
  const items = listing?.items ?? [];
  const hasFilters = Boolean(
    filters.q?.trim() ||
    filters.strategyId ||
    filters.period ||
    filters.scope === "mine",
  );

  function openPublish() {
    setName(suggestPresetName(form, activeStrategy).slice(0, 48));
    setDescription(initialDescription ?? "");
    setPublishOpen(true);
  }

  async function publish(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (publishing || validation || !name.trim()) return;
    setPublishing(true);
    try {
      if (await onPublish(name.trim(), description.trim()))
        setPublishOpen(false);
    } finally {
      setPublishing(false);
    }
  }

  return (
    <section className="plaza-layout" aria-labelledby="plaza-title">
      <header className="plaza-header">
        <div>
          <h2 id="plaza-title">策略广场</h2>
          <p>
            浏览团队成员分享的量化策略方案，一键添加到已保存策略或直接载入工作台验证
          </p>
        </div>
        <button
          type="button"
          className="primary"
          aria-expanded={publishOpen}
          disabled={publishing}
          onClick={publishOpen ? () => setPublishOpen(false) : openPublish}
        >
          {publishOpen ? "收起发布面板" : "分享当前策略"}
        </button>
      </header>
      {message ? (
        <p className="notice plaza-status" role="status">
          {message}
        </p>
      ) : null}

      {publishOpen ? (
        <form
          className="plaza-publish-box"
          data-testid="plaza-publish-box"
          onSubmit={(event) => void publish(event)}
        >
          <div className="plaza-publish-fields">
            <label className="field">
              策略名称
              <input
                required
                maxLength={48}
                value={name}
                onChange={(event) => setName(event.target.value)}
              />
            </label>
            <label className="field">
              策略说明（可选）
              <input
                maxLength={200}
                value={description}
                onChange={(event) => setDescription(event.target.value)}
              />
            </label>
          </div>
          <div className="plaza-preview">
            <div className="plaza-tags">
              <strong>
                {strategyDisplayName(strategies, form.strategyId)}
              </strong>
              <span className="tag num">{period}</span>
              <span>{presetSummary(activeStrategy, params)}</span>
            </div>
            <p className="plaza-meta num">
              {executionSummary(form.capital, form.feeBps, form.slippageBps)}
            </p>
          </div>
          {validation ? (
            <p className="field-error" role="alert">
              {validation.message}
            </p>
          ) : null}
          <button
            type="submit"
            className="primary"
            disabled={publishing || Boolean(validation) || !name.trim()}
          >
            {publishing ? "发布中…" : "发布到策略广场"}
          </button>
        </form>
      ) : null}

      <div className="plaza-filters">
        <input
          type="search"
          aria-label="搜索策略广场"
          placeholder="搜索策略名称、说明或作者…"
          value={filters.q ?? ""}
          onChange={(event) =>
            onFiltersChange({ ...filters, q: event.target.value })
          }
        />
        <select
          aria-label="策略类型筛选"
          value={filters.strategyId ?? ""}
          onChange={(event) =>
            onFiltersChange({ ...filters, strategyId: event.target.value })
          }
        >
          <option value="">全部类型</option>
          {strategies.map((item) => (
            <option key={item.id} value={item.id}>
              {item.name}
            </option>
          ))}
        </select>
        <select
          aria-label="周期筛选"
          value={filters.period ?? ""}
          onChange={(event) =>
            onFiltersChange({ ...filters, period: event.target.value })
          }
        >
          <option value="">全部周期</option>
          <option value="1d">日线</option>
          <option value="5m">5 分钟</option>
        </select>
        <div className="seg-group" role="group" aria-label="分享范围">
          {scopeOptions.map(([scope, label]) => (
            <button
              key={scope}
              className="seg-btn"
              type="button"
              aria-pressed={(filters.scope ?? "all") === scope}
              onClick={() =>
                onFiltersChange({
                  ...filters,
                  scope: scope === "all" ? undefined : scope,
                })
              }
            >
              {label}
            </button>
          ))}
        </div>
        <div className="seg-group" role="group" aria-label="排序方式">
          {sortOptions.map(([sort, label]) => (
            <button
              key={sort}
              className="seg-btn"
              type="button"
              aria-pressed={(filters.sort ?? "recent") === sort}
              onClick={() =>
                onFiltersChange({
                  ...filters,
                  sort: sort === "recent" ? undefined : sort,
                })
              }
            >
              {label}
            </button>
          ))}
        </div>
      </div>

      {listError ? (
        <p className="notice" role="alert">
          {listError}
        </p>
      ) : loading ? (
        <p className="plaza-empty" role="status">
          正在加载分享策略…
        </p>
      ) : items.length === 0 ? (
        <div className="plaza-empty">
          <h3>{hasFilters ? "没有匹配的策略" : "还没有分享的策略"}</h3>
          {hasFilters ? (
            <button type="button" onClick={() => onFiltersChange({})}>
              清除筛选
            </button>
          ) : !publishOpen ? (
            <button type="button" onClick={openPublish}>
              发布首个策略
            </button>
          ) : null}
        </div>
      ) : (
        <div className="plaza-grid">
          {items.map((item) => (
            <PlazaCard
              key={item.id}
              item={item}
              strategies={strategies}
              onImport={onImport}
              onLoad={onLoad}
              onUnshare={onUnshare}
            />
          ))}
        </div>
      )}
    </section>
  );
}
