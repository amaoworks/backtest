export interface PlaybackBar {
  time: string;
  position: number;
}

export interface PlaybackEvent {
  barIndex: number;
}

export interface PlaybackFrame<
  Bar extends PlaybackBar,
  Event extends PlaybackEvent,
> {
  bars: Bar[];
  events: Event[];
  position: { time: string; value: number }[];
}

export function playbackFrame<
  Bar extends PlaybackBar,
  Event extends PlaybackEvent,
>(
  bars: Bar[],
  events: Event[],
  cursor: number | null,
): PlaybackFrame<Bar, Event> {
  const visibleBars =
    cursor === null ? bars : bars.filter((_, index) => index <= cursor);
  const visibleEvents =
    cursor === null
      ? events
      : events.filter((event) => event.barIndex <= cursor);
  return {
    bars: visibleBars,
    events: visibleEvents,
    position: visibleBars.map((bar) => ({
      time: bar.time,
      value: bar.position,
    })),
  };
}
