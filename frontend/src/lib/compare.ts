export interface CompareSide {
  compareKey: string;
  benchmarkKey: string;
  dates: string[];
}

export interface OverlayDecision {
  overlay: boolean;
  deltaOverlay: boolean;
  reason: string | null;
}

const MISMATCH = "行情版本、区间或初始资金不一致，不能叠加。";
const BENCHMARK = "两次回测的基准不同，可切换到累计盈亏或回撤查看叠加";

export function overlayCompatibility(
  current: CompareSide,
  reference: CompareSide,
): OverlayDecision {
  const sameDates =
    current.dates.length === reference.dates.length &&
    current.dates.every((day, index) => day === reference.dates[index]);
  if (current.compareKey !== reference.compareKey || !sameDates) {
    return { overlay: false, deltaOverlay: false, reason: MISMATCH };
  }
  if (current.benchmarkKey !== reference.benchmarkKey) {
    return { overlay: true, deltaOverlay: false, reason: BENCHMARK };
  }
  return { overlay: true, deltaOverlay: true, reason: null };
}
