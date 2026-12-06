import { useQuery } from "@tanstack/react-query";
import { useDeferredValue, useEffect, useRef, useState } from "react";
import { api } from "../../api/client";
import { normalizeUsSymbol, parseSymbolBatch } from "../../lib/form";
import type { SymbolInfo, SymbolSearchItem, WatchlistItem } from "./types";

export function SymbolPicker({
  value,
  watchlist,
  quoteOnline,
  error,
  onChange,
  onImportSymbols,
  onDeleteSymbol,
}: {
  value: string;
  watchlist: WatchlistItem[];
  quoteOnline: boolean;
  error: string | null;
  onChange: (code: string) => void;
  onImportSymbols: (codes: string[]) => Promise<void>;
  onDeleteSymbol: (code: string) => Promise<void>;
}) {
  const [open, setOpen] = useState(false);
  const [batchOpen, setBatchOpen] = useState(false);
  const [batchText, setBatchText] = useState("");
  const [importing, setImporting] = useState(false);
  const [symbolNote, setSymbolNote] = useState("");
  const containerRef = useRef<HTMLDivElement | null>(null);
  const deferredQuery = useDeferredValue(value.trim());

  const search = useQuery({
    queryKey: ["symbol-search", deferredQuery],
    queryFn: () =>
      api<{ items: SymbolSearchItem[] }>(
        `/api/symbols?q=${encodeURIComponent(deferredQuery)}&limit=12`,
      ),
    enabled: open,
    staleTime: 30_000,
  });

  useEffect(() => {
    if (!open) return;
    function onPointerDown(event: MouseEvent) {
      if (
        containerRef.current &&
        !containerRef.current.contains(event.target as Node)
      ) {
        setOpen(false);
      }
    }
    document.addEventListener("mousedown", onPointerDown);
    return () => document.removeEventListener("mousedown", onPointerDown);
  }, [open]);

  async function verifySymbol(code: string) {
    if (!/^US\.[A-Z][A-Z0-9.]{0,15}$/.test(code)) {
      setSymbolNote("");
      return;
    }
    const local = watchlist.find((item) => item.code === code);
    if (!quoteOnline) {
      setSymbolNote(local ? `${local.name}（${local.stock_type}）` : "");
      return;
    }
    try {
      const info = await api<SymbolInfo>(
        `/api/symbols/${encodeURIComponent(code)}`,
      );
      setSymbolNote(
        `${info.name}（${info.stock_type}${info.listing_date ? ` · 上市 ${info.listing_date}` : ""}）`,
      );
    } catch (err) {
      setSymbolNote(err instanceof Error ? err.message : "暂无法校验富途代码");
    }
  }

  function selectCode(code: string) {
    const normalized = normalizeUsSymbol(code);
    onChange(normalized);
    setOpen(false);
    void verifySymbol(normalized);
  }

  async function handleBatchImport() {
    const parsed = parseSymbolBatch(batchText);
    if (parsed.length === 0) return;
    setImporting(true);
    try {
      await onImportSymbols(parsed);
      setBatchText("");
      setBatchOpen(false);
    } finally {
      setImporting(false);
    }
  }

  async function handleFileImport(file: File) {
    const text = await file.text();
    const parsed = parseSymbolBatch(text);
    if (parsed.length === 0) return;
    setImporting(true);
    try {
      await onImportSymbols(parsed);
      setBatchOpen(false);
    } finally {
      setImporting(false);
    }
  }

  const results = search.data?.items ?? [];

  return (
    <div className="symbol-picker" ref={containerRef}>
      <div className="field">
        <div className="field-head">
          <label htmlFor="symbol-search-input">标的搜索</label>
          <button
            type="button"
            className="link-btn"
            onClick={() => {
              setOpen(false);
              setBatchOpen((prev) => !prev);
            }}
          >
            {batchOpen ? "收起导入" : "+ 导入标的"}
          </button>
        </div>
        <div className="symbol-input-wrap">
          <input
            id="symbol-search-input"
            aria-label="代码"
            placeholder="搜索代码或名称，如 SPY / AAPL / 英伟达"
            value={value}
            autoComplete="off"
            onFocus={() => setOpen(true)}
            onChange={(event) => {
              onChange(event.target.value.toUpperCase());
              setOpen(true);
            }}
            onKeyDown={(event) => {
              if (event.key === "Escape") {
                setOpen(false);
              } else if (event.key === "Enter" && open && results.length > 0) {
                event.preventDefault();
                selectCode(results[0].code);
              }
            }}
            onBlur={() => {
              const trimmed = value.trim();
              if (trimmed && /^[A-Z][A-Z0-9.]{0,15}$/.test(trimmed)) {
                const normalized = normalizeUsSymbol(trimmed);
                onChange(normalized);
                void verifySymbol(normalized);
              } else {
                void verifySymbol(trimmed);
              }
            }}
          />
          {value &&
          /^US\.[A-Z][A-Z0-9.]{0,15}$/.test(value) &&
          !watchlist.some((item) => item.code === value) ? (
            <button
              type="button"
              className="btn-small symbol-quick-import"
              title="导入当前标的到自选列表"
              onClick={() => void onImportSymbols([value])}
            >
              +自选
            </button>
          ) : null}
          {open ? (
            <div
              className="symbol-dropdown"
              role="listbox"
              aria-label="标的搜索结果"
            >
              {search.isPending ? (
                <div className="symbol-empty muted">正在搜索标的…</div>
              ) : results.length === 0 ? (
                <div className="symbol-empty muted">
                  未找到匹配标的，可直接输入如 US.NVDA
                </div>
              ) : (
                results.map((item) => (
                  <div
                    key={item.code}
                    className={`symbol-option ${item.code === value ? "active" : ""}`}
                    role="option"
                    aria-selected={item.code === value}
                  >
                    <button
                      type="button"
                      className="symbol-option-main"
                      onMouseDown={(event) => {
                        event.preventDefault();
                        selectCode(item.code);
                      }}
                    >
                      <span className="symbol-option-top">
                        <strong className="num">{item.code}</strong>
                        <span className="tag">{item.stock_type}</span>
                      </span>
                      <span className="symbol-option-name">{item.name}</span>
                    </button>
                    {item.imported ? (
                      <span className="tag tag-mint">已导入</span>
                    ) : (
                      <button
                        type="button"
                        className="btn-small"
                        onMouseDown={(event) => {
                          event.preventDefault();
                          void onImportSymbols([item.code]);
                        }}
                      >
                        导入
                      </button>
                    )}
                  </div>
                ))
              )}
            </div>
          ) : null}
        </div>

        {symbolNote ? <span className="subline">{symbolNote}</span> : null}
        {error ? <span className="field-error">{error}</span> : null}
      </div>

      {watchlist.length > 0 ? (
        <div className="watchlist-bar" aria-label="已导入标的">
          {watchlist.map((item) => (
            <span
              key={item.code}
              className={`chip ${item.code === value ? "active" : ""}`}
            >
              <button
                type="button"
                className="chip-select num"
                title={`${item.name} (${item.stock_type})`}
                onClick={() => selectCode(item.code)}
              >
                {item.code.replace(/^US\./, "")}
              </button>
              <button
                type="button"
                className="chip-remove"
                aria-label={`移除 ${item.code}`}
                onClick={() => void onDeleteSymbol(item.code)}
              >
                ×
              </button>
            </span>
          ))}
        </div>
      ) : null}

      {batchOpen ? (
        <div className="import-box" data-testid="symbol-import-box">
          <textarea
            aria-label="批量导入标的"
            rows={3}
            placeholder="输入多个美股代码，用逗号、空格或换行分隔，例如：&#10;SPY, QQQ, NVDA, AAPL, TSLA"
            value={batchText}
            onChange={(event) => setBatchText(event.target.value)}
          />
          <div className="toolbar">
            <button
              type="button"
              className="btn-small primary"
              disabled={importing || !batchText.trim()}
              onClick={() => void handleBatchImport()}
            >
              {importing ? "导入中…" : "确认导入"}
            </button>
            <label className="btn-small btn-file-label">
              从文本导入
              <input
                type="file"
                accept=".txt,.csv"
                hidden
                onChange={(event) => {
                  const file = event.target.files?.[0];
                  if (file) void handleFileImport(file);
                  event.target.value = "";
                }}
              />
            </label>
          </div>
        </div>
      ) : null}
    </div>
  );
}
