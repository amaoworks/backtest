import { useState } from "react";
import {
  presetSummary,
  strategyDisplayName,
  suggestPresetName,
  type SetupInput,
  type StrategySchema,
} from "../../lib/form";
import type { SavedStrategyItem } from "./types";

export function StrategyPresets({
  form,
  strategies,
  presets,
  activePresetId,
  disabled,
  onSaveNew,
  onUpdateExisting,
  onApply,
  onDelete,
  onShare,
  onUnshare,
  onOpenPlaza,
}: {
  form: SetupInput;
  strategies: StrategySchema[];
  presets: SavedStrategyItem[];
  activePresetId: string | null;
  disabled: boolean;
  onSaveNew: (name: string, description: string) => Promise<void>;
  onUpdateExisting: (
    id: string,
    name: string,
    description: string,
  ) => Promise<void>;
  onApply: (preset: SavedStrategyItem) => void;
  onDelete: (id: string) => Promise<void>;
  onShare: (preset: SavedStrategyItem) => Promise<void>;
  onUnshare: (sharedId: string) => Promise<void>;
  onOpenPlaza?: () => void;
}) {
  const [saveOpen, setSaveOpen] = useState(false);
  const [name, setName] = useState("");
  const [description, setDescription] = useState("");
  const [saving, setSaving] = useState(false);
  const [actionPending, setActionPending] = useState(false);

  const activePreset = presets.find((item) => item.id === activePresetId);

  function openSaveBox() {
    if (!saveOpen) {
      setName(
        activePreset?.name ??
          suggestPresetName(
            form,
            strategies.find((item) => item.id === form.strategyId),
          ),
      );
      setDescription(activePreset?.description ?? "");
    }
    setSaveOpen((prev) => !prev);
  }

  async function handleSave(overwrite: boolean) {
    const trimmed = name.trim();
    if (!trimmed) return;
    setSaving(true);
    try {
      if (overwrite && activePreset) {
        await onUpdateExisting(activePreset.id, trimmed, description.trim());
      } else {
        await onSaveNew(trimmed, description.trim());
      }
      setSaveOpen(false);
    } finally {
      setSaving(false);
    }
  }

  async function runPresetAction(action: () => Promise<void>) {
    setActionPending(true);
    try {
      await action();
    } finally {
      setActionPending(false);
    }
  }

  return (
    <div className="presets-block">
      <div className="field-head">
        <span className="subline">
          已保存策略{presets.length > 0 ? ` (${presets.length})` : ""}
        </span>
        <div className="toolbar preset-header-actions">
          {onOpenPlaza ? (
            <button type="button" className="link-btn" onClick={onOpenPlaza}>
              策略广场 <span aria-hidden="true">↗</span>
            </button>
          ) : null}
          <button
            type="button"
            className="link-btn"
            disabled={disabled}
            onClick={openSaveBox}
          >
            {saveOpen ? "取消保存" : "保存当前策略"}
          </button>
        </div>
      </div>

      {saveOpen ? (
        <div className="save-preset-box" data-testid="save-strategy-box">
          <input
            aria-label="策略方案名称"
            maxLength={48}
            placeholder="输入策略名称，如 纳指双均线 8/21"
            value={name}
            onChange={(event) => setName(event.target.value)}
          />
          <input
            aria-label="策略备注"
            maxLength={200}
            placeholder="备注（可选）"
            value={description}
            onChange={(event) => setDescription(event.target.value)}
          />
          <div className="toolbar">
            <button
              type="button"
              className="btn-small primary"
              disabled={saving || disabled || !name.trim()}
              onClick={() => void handleSave(false)}
            >
              {saving ? "保存中…" : "另存为新策略"}
            </button>
            {activePreset ? (
              <button
                type="button"
                className="btn-small"
                disabled={saving || disabled || !name.trim()}
                onClick={() => void handleSave(true)}
              >
                覆盖「{activePreset.name}」
              </button>
            ) : null}
          </div>
        </div>
      ) : null}

      {presets.length > 0 ? (
        <div className="preset-list" aria-label="已保存方案列表">
          {presets.map((preset) => {
            const definition = strategies.find(
              (item) => item.id === preset.strategy_id,
            );
            const summary = presetSummary(definition, preset.params);
            const isActive = preset.id === activePresetId;
            const sharedId = preset.shared_id;
            return (
              <div
                key={preset.id}
                className={`preset-card ${isActive ? "active" : ""}`}
              >
                <button
                  type="button"
                  className="preset-card-main"
                  onClick={() => onApply(preset)}
                >
                  <span className="preset-card-head">
                    <strong title={preset.name}>{preset.name}</strong>
                    <span className="preset-card-tags">
                      <span className="tag">{preset.period}</span>
                      {sharedId ? (
                        <span className="tag tag-accent">已分享</span>
                      ) : null}
                    </span>
                  </span>
                  <span className="preset-card-meta">
                    {strategyDisplayName(strategies, preset.strategy_id)}
                    {summary ? ` · ${summary}` : ""}
                  </span>
                  {preset.description ? (
                    <span className="preset-card-desc">
                      {preset.description}
                    </span>
                  ) : null}
                </button>
                <div className="preset-card-actions">
                  <button
                    type="button"
                    className="btn-small"
                    aria-label={`${sharedId ? "同步分享方案" : "分享方案"} ${preset.name}`}
                    title={
                      sharedId ? "将当前已保存配置同步到策略广场" : undefined
                    }
                    disabled={actionPending}
                    onClick={() => void runPresetAction(() => onShare(preset))}
                  >
                    {sharedId ? "同步" : "分享"}
                  </button>
                  {sharedId ? (
                    <button
                      type="button"
                      className="btn-small"
                      aria-label={`取消分享方案 ${preset.name}`}
                      title="从策略广场撤回分享"
                      disabled={actionPending}
                      onClick={() =>
                        void runPresetAction(() => onUnshare(sharedId))
                      }
                    >
                      撤回
                    </button>
                  ) : null}
                  <button
                    type="button"
                    className="chip-remove"
                    aria-label={`删除方案 ${preset.name}`}
                    disabled={actionPending}
                    onClick={() =>
                      void runPresetAction(() => onDelete(preset.id))
                    }
                  >
                    ×
                  </button>
                </div>
              </div>
            );
          })}
        </div>
      ) : null}
    </div>
  );
}
