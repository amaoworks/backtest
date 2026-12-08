import type { components, operations } from "../../api/schema";
import type { StrategyId, StrategyParams } from "../../lib/form";

export interface FillLocation {
  day: number;
  index: number;
}

interface OpenPosition {
  quantity: number;
  unrealizedPnl: number;
}

export interface LegSummary {
  id: string;
  name: string;
  role: "base" | "overlay";
  direction: "long" | "short";
  netPnl: number;
  realizedPnl: number;
  unrealizedPnl: number;
  totalFees: number;
  fills: number;
  closed: number;
  wins: number;
  openPosition: OpenPosition;
}

export interface Summary {
  netPnl: number;
  netReturn: number;
  benchmarkPnl: number;
  delta: number;
  ddA: number;
  ddB: number;
  pctA: number;
  pctB: number;
  closed: number;
  wins: number;
  winRate: number | null;
  maxPosition: number;
  totalFees: number;
  openPosition: OpenPosition;
  legs?: LegSummary[];
  realizedPnl?: number;
  worstDay?: string;
  lastFill?: FillLocation | null;
}

export interface OverviewDay {
  date: string;
  pnlA: number;
  pnlB: number;
  delta: number;
  dailyPnl: number;
  dailyDelta?: number;
  periodDrawA: number;
  periodDrawB: number;
  fills: number;
}

export interface Bar {
  time: string;
  date?: string;
  open: number;
  high: number;
  low: number;
  close: number;
  volume?: number;
  position: number;
  pnlA?: number;
  pnlB?: number;
}

export interface TradeEvent {
  kind: "submit" | "fill" | "cancel";
  side: "BUY" | "SELL";
  barIndex: number;
  ts: string;
  price: number;
  quantity: number;
  orderId: number;
  fee?: number;
  realizedPnl?: number;
  legId?: string;
  legName?: string;
  reasonCode: string;
  reason: string;
}

export interface DayPayload {
  date: string;
  granularity: "daily" | "intraday";
  focusIndex: number;
  bars: Bar[];
  events: TradeEvent[];
  legEvents?: TradeEvent[];
}

export interface ChartFill extends TradeEvent {
  date: string;
}

export interface ChartPayload {
  resolution: "1d" | "5m" | "1d_agg";
  granularity: "daily" | "intraday";
  totalBars: number;
  bars: Bar[];
  fills: ChartFill[];
  legFills?: ChartFill[];
}

export type TradeScope = "portfolio" | "legs";

export interface JobView {
  id: string;
  status: "queued" | "running" | "succeeded" | "failed" | "canceled" | string;
  stage: string | null;
  queue_position: number | null;
  label: string | null;
  strategy: string | null;
  symbol: string | null;
  period: string | null;
  start_date: string | null;
  end_date: string | null;
  capital?: number | null;
  created_at: string | null;
  started_at?: string | null;
  finished_at?: string | null;
  error: { code: string; message: string | null } | null;
  summary: Summary | null;
  compare_key: string | null;
  benchmark_key: string | null;
  config?: Record<string, unknown>;
  dates?: string[];
}

export interface SummaryDocument {
  summary: Summary;
  source?: string;
  labelA?: string;
  labelB?: string;
  granularity?: "daily" | "intraday";
  capital?: number;
  compareKey?: string;
  benchmarkKey?: string;
  meta?: {
    jobId?: string;
    appVersion?: string;
    createdAt?: string;
    engine?: { name: string; version: string };
    data?: {
      source: string;
      symbol: string;
      period: string;
      adjustment: string;
      snapshotHash: string;
      marketHash: string;
      warmupBars: number;
    };
    warnings?: string[];
  };
}

export interface UploadItem {
  id: string;
  filename: string | null;
  symbol: string | null;
  period: string | null;
  rows: number | null;
  first_date: string | null;
  last_date: string | null;
  adjustment: string | null;
  created_at: string | null;
}

export interface SymbolInfo {
  code: string;
  name: string;
  stock_type: string;
  listing_date: string | null;
}

export interface SymbolSearchItem {
  code: string;
  name: string;
  stock_type: string;
  listing_date: string | null;
  imported: boolean;
  source: "watchlist" | "catalog" | "cache" | "custom";
}

export interface WatchlistItem {
  id: string;
  code: string;
  name: string;
  stock_type: string;
  listing_date: string | null;
  created_at: string | null;
}

export interface WatchlistImportResponse {
  imported: string[];
  skipped: string[];
  invalid: string[];
  items: WatchlistItem[];
}

export interface SavedStrategyItem {
  id: string;
  name: string;
  description: string | null;
  strategy_id: StrategyId;
  params: StrategyParams;
  period: "1d" | "5m";
  capital: number;
  fee_bps: number;
  slippage_bps: number;
  created_at: string | null;
  updated_at: string | null;
  shared_id?: string | null;
  imported_from_id?: string | null;
}

export type PlazaStrategyItem = components["schemas"]["PlazaItemOut"];
export type PlazaListResponse = components["schemas"]["PlazaListOut"];
export type PlazaImportResponse = Omit<
  components["schemas"]["PlazaImportOut"],
  "preset"
> & { preset: SavedStrategyItem };
type PlazaQuery = NonNullable<
  operations["listPlazaStrategies"]["parameters"]["query"]
>;
export type PlazaScope = NonNullable<PlazaQuery["scope"]>;
export type PlazaSort = NonNullable<PlazaQuery["sort"]>;

export interface CompareResponse {
  overlay: boolean;
  delta_overlay: boolean;
  reason: string | null;
  overview: OverviewDay[];
}

export interface AdminFutuConfig {
  source: "database" | "env";
  api_base: string;
  api_key_masked: string;
  has_api_key: boolean;
  has_private_key: boolean;
  private_key_source: "database" | "env_file" | "env_inline" | "none";
  sign_alg: "Ed25519" | "RSA-SHA256";
  rate_limit_per_30s: number;
  time_key_semantics: "bar_start" | "bar_end";
  can_save_private_key: boolean;
  decrypt_error: string | null;
  updated_at: string | null;
  updated_by: string | null;
}

export interface AdminFutuStatus {
  connected: boolean;
  used_quota: number | null;
  remaining_quota: number | null;
  checked_at: string | null;
  detail: string | null;
  config: AdminFutuConfig;
}

export interface AdminFutuTestResult {
  ok: boolean;
  used_quota?: number;
  remaining_quota?: number;
  code?: string;
  message: string;
}

export type QuoteSourceName = "futu" | "massive" | "tiingo";

export interface AdminTokenConfig {
  source: "database" | "env";
  api_base: string;
  api_key_masked: string;
  has_api_key: boolean;
  rate_limit: number;
  updated_at: string | null;
  updated_by: string | null;
}

export interface AdminSourceConnection {
  connected: boolean;
  status: string;
  checked_at: string | null;
  detail: string | null;
}

export interface AdminSourcesStatus {
  priority: QuoteSourceName[];
  enabled: Record<QuoteSourceName, boolean>;
  policy_source: "database" | "env";
  updated_at: string | null;
  updated_by: string | null;
  connections: Record<QuoteSourceName, AdminSourceConnection>;
  massive: AdminTokenConfig;
  tiingo: AdminTokenConfig;
}
