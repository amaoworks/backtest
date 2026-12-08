export function reviewStamp(
  selectedDate: string,
  bar: { time: string; date?: string },
): string {
  return `${bar.date ?? selectedDate}T${bar.time}`;
}

export function etWallClockAsUtc(stamp: string): number {
  const matched = stamp.match(/^(\d{4})-(\d{2})-(\d{2})[T ](\d{2}):(\d{2})/);
  if (!matched) {
    return Math.floor(Date.parse(stamp) / 1000);
  }
  const [, year, month, day, hour, minute] = matched;
  return Math.floor(
    Date.UTC(
      Number(year),
      Number(month) - 1,
      Number(day),
      Number(hour),
      Number(minute),
    ) / 1000,
  );
}

export function money(value: number): string {
  const normalized = Math.abs(value) < 0.005 ? 0 : value;
  const sign = normalized < 0 ? "-" : "";
  return `${sign}$${Math.abs(normalized).toLocaleString("en-US", {
    minimumFractionDigits: 2,
    maximumFractionDigits: 2,
  })}`;
}

export function signedMoney(value: number): string {
  const normalized = Math.abs(value) < 0.005 ? 0 : value;
  const prefix = normalized > 0 ? "+" : "";
  return `${prefix}${money(normalized)}`;
}

export function percent(value: number | null): string {
  if (value === null) {
    return "—";
  }
  return `${(value * 100).toLocaleString("en-US", {
    minimumFractionDigits: 2,
    maximumFractionDigits: 2,
  })}%`;
}

export function drawdownPercent(value: number): string {
  return `${value.toLocaleString("en-US", {
    minimumFractionDigits: 2,
    maximumFractionDigits: 2,
  })}%`;
}

export function shares(value: number): string {
  return Math.round(value).toLocaleString("en-US");
}

export function positionLabel(quantity: number): string {
  if (quantity === 0) return "空仓";
  return `${quantity < 0 ? "空头" : "多头"} ${shares(Math.abs(quantity))} 股`;
}

export function price2(value: number): string {
  return `$${value.toLocaleString("en-US", {
    minimumFractionDigits: 2,
    maximumFractionDigits: 2,
  })}`;
}

export function tone(value: number): "up" | "down" | "" {
  if (value > 0.005) return "up";
  if (value < -0.005) return "down";
  return "";
}

const etFormatter = new Intl.DateTimeFormat("zh-CN", {
  timeZone: "America/New_York",
  year: "numeric",
  month: "2-digit",
  day: "2-digit",
  hour: "2-digit",
  minute: "2-digit",
  hour12: false,
});

export function formatDateTimeEt(iso: string | null | undefined): string {
  if (!iso) return "—";
  const parsed = new Date(iso);
  if (Number.isNaN(parsed.getTime())) return iso;
  return `${etFormatter.format(parsed)} ET`;
}
