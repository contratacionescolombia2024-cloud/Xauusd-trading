"""Technical indicators for XAUUSD scalping strategy."""

import logging
from typing import Dict

import numpy as np
import pandas as pd

logger = logging.getLogger("xauusd_bot")


def calculate_ema(series: pd.Series, period: int) -> pd.Series:
    """Exponential Moving Average using pandas ewm."""
    return series.ewm(span=period, adjust=False).mean()


def calculate_rsi(series: pd.Series, period: int = 14) -> pd.Series:
    """Standard RSI calculation.

    Returns a Series of RSI values (0-100).
    """
    delta = series.diff()
    gain = delta.clip(lower=0)
    loss = -delta.clip(upper=0)

    avg_gain = gain.ewm(com=period - 1, min_periods=period).mean()
    avg_loss = loss.ewm(com=period - 1, min_periods=period).mean()

    rs = avg_gain / avg_loss.replace(0, np.nan)
    rsi = 100 - (100 / (1 + rs))
    return rsi.fillna(50)


def calculate_macd(
    series: pd.Series,
    fast: int = 12,
    slow: int = 26,
    signal: int = 9,
) -> Dict[str, pd.Series]:
    """MACD indicator.

    Returns dict with keys: 'macd', 'signal', 'histogram'.
    """
    ema_fast = calculate_ema(series, fast)
    ema_slow = calculate_ema(series, slow)
    macd_line = ema_fast - ema_slow
    signal_line = calculate_ema(macd_line, signal)
    histogram = macd_line - signal_line
    return {
        "macd": macd_line,
        "signal": signal_line,
        "histogram": histogram,
    }


def calculate_atr(
    high: pd.Series,
    low: pd.Series,
    close: pd.Series,
    period: int = 14,
) -> pd.Series:
    """Average True Range.

    True Range = max(H-L, |H-Cprev|, |L-Cprev|)
    """
    prev_close = close.shift(1)
    tr1 = high - low
    tr2 = (high - prev_close).abs()
    tr3 = (low - prev_close).abs()
    true_range = pd.concat([tr1, tr2, tr3], axis=1).max(axis=1)
    atr = true_range.ewm(com=period - 1, min_periods=period).mean()
    return atr


def calculate_supertrend(
    high: pd.Series,
    low: pd.Series,
    close: pd.Series,
    period: int = 10,
    multiplier: float = 3.0,
) -> pd.DataFrame:
    """SuperTrend indicator.

    Returns a DataFrame with columns:
        - 'supertrend': price level of the SuperTrend line
        - 'direction': 1 = uptrend (bullish), -1 = downtrend (bearish)
    """
    atr = calculate_atr(high, low, close, period)
    hl2 = (high + low) / 2

    upper_band = hl2 + multiplier * atr
    lower_band = hl2 - multiplier * atr

    n = len(close)
    supertrend = np.zeros(n)
    direction = np.zeros(n, dtype=int)

    close_arr = close.values
    upper_arr = upper_band.values
    lower_arr = lower_band.values

    # Initialise first valid bar
    first_valid = atr.first_valid_index()
    start_idx = close.index.get_loc(first_valid) if first_valid is not None else period

    # Carry forward bands
    final_upper = upper_arr.copy()
    final_lower = lower_arr.copy()

    for i in range(start_idx, n):
        # Final upper band
        if i == start_idx:
            final_upper[i] = upper_arr[i]
            final_lower[i] = lower_arr[i]
        else:
            final_upper[i] = (
                upper_arr[i]
                if upper_arr[i] < final_upper[i - 1] or close_arr[i - 1] > final_upper[i - 1]
                else final_upper[i - 1]
            )
            final_lower[i] = (
                lower_arr[i]
                if lower_arr[i] > final_lower[i - 1] or close_arr[i - 1] < final_lower[i - 1]
                else final_lower[i - 1]
            )

        # Direction and SuperTrend value
        if i == start_idx:
            direction[i] = 1 if close_arr[i] > final_upper[i] else -1
            supertrend[i] = final_lower[i] if direction[i] == 1 else final_upper[i]
        else:
            if direction[i - 1] == -1 and close_arr[i] > final_upper[i]:
                direction[i] = 1
            elif direction[i - 1] == 1 and close_arr[i] < final_lower[i]:
                direction[i] = -1
            else:
                direction[i] = direction[i - 1]

            supertrend[i] = final_lower[i] if direction[i] == 1 else final_upper[i]

    result = pd.DataFrame(
        {"supertrend": supertrend, "direction": direction},
        index=close.index,
    )
    # Rows before indicator is valid are 0; replace with NaN for supertrend
    result.loc[result["direction"] == 0, "supertrend"] = np.nan
    return result


def get_all_indicators(df: pd.DataFrame) -> pd.DataFrame:
    """Calculate all indicators and append them as columns to the DataFrame.

    Input DataFrame must have columns: open, high, low, close, volume
    Added columns:
        ema8, ema21, ema50, rsi14, macd, macd_signal, macd_hist,
        atr14, supertrend, st_direction
    """
    if df.empty or len(df) < 30:
        logger.warning("get_all_indicators: not enough data (%d rows)", len(df))
        return df

    out = df.copy()

    try:
        out["ema8"] = calculate_ema(out["close"], 8)
        out["ema21"] = calculate_ema(out["close"], 21)
        out["ema50"] = calculate_ema(out["close"], 50)

        out["rsi14"] = calculate_rsi(out["close"], 14)

        macd_data = calculate_macd(out["close"])
        out["macd"] = macd_data["macd"]
        out["macd_signal"] = macd_data["signal"]
        out["macd_hist"] = macd_data["histogram"]

        out["atr14"] = calculate_atr(out["high"], out["low"], out["close"], 14)

        st = calculate_supertrend(out["high"], out["low"], out["close"], period=10, multiplier=3.0)
        out["supertrend"] = st["supertrend"]
        out["st_direction"] = st["direction"]

    except Exception as exc:
        logger.error("get_all_indicators error: %s", exc)

    return out
