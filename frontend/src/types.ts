export type ThemeMode = "dark" | "light";
export type NavTab =
  | "dashboard"
  | "option_chain"
  | "positions"
  | "backtest"
  | "pine_tester"
  | "historical"
  | "settings"
  | "indicator_settings"
  | "logs";

export interface CandlePoint {
  timestamp: string;
  epoch_sec: number;
  trading_date: string;
  open: number;
  high: number;
  low: number;
  close: number;
  volume: number;
  oi: number | null;
  is_complete?: boolean;
  incomplete_reason?: string | null;
  rsi: number | null;
  prev_rsi: number | null;
  candle_color?: string;
  opposite_rsi?: number | null;
  entry_satisfied?: boolean;
  entry_allowed?: boolean;
  entry_reason?: string;
  exit_satisfied?: boolean;
  exit_reason?: string;
  marker?: "ENTRY" | "EXIT" | null;
  execution_price?: number | null;
  cp_delta_vol?: number | null;
  cp_support?: number | null;
  cp_resistance?: number | null;
  lux_support?: number | null;
  lux_resistance?: number | null;
  lux_osc?: number | null;
}

export interface OverlayMarker {
  epoch_sec: number;
  timestamp: string;
  position: "aboveBar" | "belowBar";
  color: string;
  shape: "arrowUp" | "arrowDown" | "circle";
  text: string;
  kind?: string;
}

export interface ChartPrimeBox {
  id: string;
  kind: "support" | "resistance";
  pivot_epoch: number;
  confirm_epoch: number;
  right_epoch: number;
  top: number;
  bottom: number;
  border_color: string;
  border_style: "solid" | "dashed";
  bgcolor: string;
  text: string;
}

export interface ChartOverlays {
  chartprime?: {
    attribution?: string;
    boxes: ChartPrimeBox[];
    markers: OverlayMarker[];
    events: any[];
  };
  luxalgo?: {
    attribution?: string;
    resistance_segments: { epoch_sec: number; timestamp: string; value: number }[][];
    support_segments: { epoch_sec: number; timestamp: string; value: number }[][];
    markers: OverlayMarker[];
    events: any[];
  };
}

export interface ChartSeriesData {
  instrument_key: string;
  trading_symbol: string;
  strike_price?: number;
  expiry?: string;
  option_type?: string;
  lot_size?: number;
  current_premium?: number;
  candles: CandlePoint[];
  overlays?: ChartOverlays;
  no_trade_reason?: string | null;
}

export interface BacktestTrade {
  trade_number: number;
  trade_date: string;
  instrument_key: string;
  trading_symbol: string;
  option_type: string;
  strike_price: number;
  expiry: string;
  timeframe: string;
  entry_signal_timestamp?: string | null;
  entry_signal_price?: number | null;
  entry_timestamp: string | null;
  entry_price: number | null;
  entry_rsi: number;
  exit_signal_timestamp?: string | null;
  exit_signal_price?: number | null;
  exit_timestamp: string | null;
  exit_price: number | null;
  exit_rsi: number | null;
  points: number | null;
  quantity: number;
  gross_pnl: number | null;
  charges: number;
  net_pnl: number | null;
  entry_explanation: string;
  exit_explanation: string;
  unresolved: boolean;
  unfilled_entry?: boolean;
}

export interface NoTradeReport {
  option_type: string;
  strike_price: number;
  instrument_key?: string;
  trading_symbol?: string;
  expiry: string;
  trade_date: string;
  message: string;
  reason: string;
}

export interface BacktestSummary {
  total_trades: number;
  unresolved_trades: number;
  winning_trades: number;
  losing_trades: number;
  win_rate: number;
  total_points: number;
  gross_profit: number;
  gross_loss: number;
  net_pnl: number;
  average_profit: number;
  average_loss: number;
  max_drawdown: number;
  longest_winning_streak: number;
  longest_losing_streak: number;
}

export interface BacktestSection {
  timeframe: "1m" | "5m";
  nifty_chart: ChartSeriesData;
  ce_charts: Record<string, ChartSeriesData>;
  pe_charts: Record<string, ChartSeriesData>;
  trades: BacktestTrade[];
  no_trade_reports: NoTradeReport[];
  summary: BacktestSummary;
}

export interface BacktestResponse {
  run_id: string;
  strategy_version: string;
  source_data_version: string;
  trade_date: string;
  expiry: string;
  timeframe_mode: "1m" | "5m" | "both";
  ordered_timeframes: ("1m" | "5m")[];
  sections: Record<string, BacktestSection>;
}

export interface StrategySettings {
  strategy_version: string;
  paper_trading: boolean;
  live_trading_enabled: boolean;
  master_kill_switch: boolean;
  timeframe: "1m" | "5m";
  min_acceptable_premium: number;
  preferred_replacement_premium: number;
  lot_size: number;
  lots_per_trade: number;
  max_daily_capital: number;
  max_capital_per_trade: number;
  max_open_positions: number;
  max_daily_loss: number;
  brokerage_per_order: number;
}

export interface ChartOverlayToggle {
  chartprime: boolean;
  luxalgo: boolean;
}

export interface IndicatorTogglesMap {
  live: { nifty: ChartOverlayToggle; ce: ChartOverlayToggle; pe: ChartOverlayToggle };
  backtest: { nifty: ChartOverlayToggle; ce: ChartOverlayToggle; pe: ChartOverlayToggle };
}
