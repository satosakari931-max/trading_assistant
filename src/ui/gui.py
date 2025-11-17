
import sys
import io
import threading
import requests
import logging
import traceback
import os
import json
from pathlib import Path
import numpy as np
from PySide6 import QtCore, QtGui, QtWidgets
import matplotlib.pyplot as plt  # kept for compatibility but not used for sparklines

# simple file logger for unexpected errors
logging.basicConfig(filename='gui_errors.log', level=logging.INFO,
                    format='%(asctime)s %(levelname)s %(message)s')

class FetchSignals(QtCore.QObject):
    finished = QtCore.Signal(object)
    error = QtCore.Signal(str)

# new: signals for image loader
class ImageSignals(QtCore.QObject):
    image_ready = QtCore.Signal(int, bytes)  # row, image bytes
    image_failed = QtCore.Signal(int, str)

class ImageFetchRunnable(QtCore.QRunnable):
    def __init__(self, row, url, signals, timeout=6):
        super().__init__()
        self.row = row
        self.url = url
        self.signals = signals
        self.timeout = timeout

    def run(self):
        if not self.url:
            self.signals.image_failed.emit(self.row, "no url")
            return
        try:
            resp = requests.get(self.url, timeout=self.timeout)
            resp.raise_for_status()
            self.signals.image_ready.emit(self.row, resp.content)
        except Exception as e:
            self.signals.image_failed.emit(self.row, str(e))

class GUI:
    def __init__(self, per_page=50):
        self.app = QtWidgets.QApplication(sys.argv)
        self.window = QtWidgets.QMainWindow()
        self.table = QtWidgets.QTableWidget()
        self.per_page = per_page
        self.api_url = ("https://api.coingecko.com/api/v3/coins/markets"
                        "?vs_currency=usd&order=market_cap_desc&per_page={}&page=1&sparkline=true")
        self.window.setWindowTitle("Trading Assistant - Market Overview")
        # background thread handle (optional)
        self._fetch_thread = None

        # threadpool + image signals
        self._threadpool = QtCore.QThreadPool.globalInstance()
        self._img_signals = ImageSignals()
        self._img_signals.image_ready.connect(self._on_image_ready, QtCore.Qt.QueuedConnection)
        self._img_signals.image_failed.connect(self._on_image_failed, QtCore.Qt.QueuedConnection)

        # store per-row sparkline data
        self._row_prices = {}
        # backoff/retry configuration (ms)
        self._base_retry_delay = 2000
        self._backoff_multiplier = 2
        self._max_backoff_ms = 60_000
        self._current_backoff = self._base_retry_delay
        # price history storage directory (project_root/data/prices)
        try:
            project_root = Path(__file__).resolve().parents[2]
        except Exception:
            project_root = Path.cwd()
        self._price_dir = project_root / "data" / "prices"
        self._price_dir.mkdir(parents=True, exist_ok=True)
        self._setup_ui()

    def _setup_ui(self):
        # table configuration
        self.table.setColumnCount(9)
        self.table.setHorizontalHeaderLabels([
            "Rank", "Coin", "Price (USD)", "24h %", "7d %", "Market Cap",
            "Volume (24h)", "Circulating Supply", "Sparkline (7d)"
        ])
        header = self.table.horizontalHeader()
        # Make the 'Coin' column flexible so the table looks good when resized,
        # keep rank/price/etc. sized to contents
        header.setSectionResizeMode(0, QtWidgets.QHeaderView.ResizeToContents)  # Rank
        header.setSectionResizeMode(1, QtWidgets.QHeaderView.Stretch)           # Coin (stretch)
        # Other columns sized to contents for compact layout
        for col in range(2, 9):
            header.setSectionResizeMode(col, QtWidgets.QHeaderView.ResizeToContents)
        self.table.verticalHeader().setVisible(False)
        self.table.setEditTriggers(QtWidgets.QAbstractItemView.NoEditTriggers)

        # central widget + layout
        central = QtWidgets.QWidget()
        vlay = QtWidgets.QVBoxLayout(central)
        vlay.setContentsMargins(6, 6, 6, 6)
        vlay.setSpacing(6)

        # controls row
        controls = QtWidgets.QHBoxLayout()
        self.refresh_btn = QtWidgets.QPushButton("Refresh")
        self.refresh_btn.clicked.connect(self.refresh)
        controls.addWidget(self.refresh_btn)

        self.search_box = QtWidgets.QLineEdit()
        self.search_box.setPlaceholderText("Filter by name or symbol...")
        # allow the search box to grow horizontally when window is resized
        self.search_box.setSizePolicy(QtWidgets.QSizePolicy.Expanding, QtWidgets.QSizePolicy.Fixed)
        self.search_box.textChanged.connect(self._filter_rows)
        controls.addWidget(self.search_box)

        controls.addStretch()
        vlay.addLayout(controls)
        # table should expand to occupy remaining vertical space
        self.table.setSizePolicy(QtWidgets.QSizePolicy.Expanding, QtWidgets.QSizePolicy.Expanding)
        vlay.addWidget(self.table)
        # layout stretch: controls row index 0, table index 1 -> table gets stretch
        vlay.setStretch(0, 0)
        vlay.setStretch(1, 1)

        self.window.setCentralWidget(central)
        self.window.resize(1200, 800)
        # ensure a status bar exists for feedback messages
        self.window.statusBar().showMessage("Ready")

        # select whole rows and track selection changes
        self.table.setSelectionBehavior(QtWidgets.QAbstractItemView.SelectRows)
        self.table.setSelectionMode(QtWidgets.QAbstractItemView.SingleSelection)
        self.table.itemSelectionChanged.connect(self._on_selection_changed)

    def create_window(self):
        # show window and start the Qt event loop
        self.window.show()
        # initial refresh (non-blocking)
        try:
            self.refresh()
        except Exception:
            pass
        return self.app.exec()

    def refresh(self):
        # avoid concurrent fetches
        if self._fetch_thread and self._fetch_thread.is_alive():
            return

        self.refresh_btn.setEnabled(False)
        self.window.statusBar().showMessage("Loading market data...")

        signals = FetchSignals()
        signals.finished.connect(self._on_data_fetched, QtCore.Qt.QueuedConnection)
        signals.error.connect(self._on_fetch_error, QtCore.Qt.QueuedConnection)

        def worker(api_url, per_page, sigs):
            try:
                resp = requests.get(api_url.format(per_page), timeout=10)
                resp.raise_for_status()
                data = resp.json()
                sigs.finished.emit(data)
            except Exception as e:
                # include HTTP status code in the error string when available so UI can react
                code = None
                try:
                    if hasattr(e, 'response') and e.response is not None:
                        code = getattr(e.response, 'status_code', None)
                except Exception:
                    code = None
                if code is not None:
                    sigs.error.emit(f"{e}||CODE:{code}")
                else:
                    sigs.error.emit(str(e))

        try:
            t = threading.Thread(target=worker, args=(self.api_url, self.per_page, signals), daemon=True)
            self._fetch_thread = t
            t.start()
        except Exception as e:
            # ensure we never let thread-start failures kill the app
            logging.exception("Failed to start fetch thread")
            self.window.statusBar().showMessage(f"Failed to start fetch: {e}")
            # schedule a retry with backoff
            self._current_backoff = min(self._current_backoff * self._backoff_multiplier, self._max_backoff_ms)
            self._schedule_next_fetch(self._current_backoff)

    def _on_data_fetched(self, data):
        try:
            # runs in main thread thanks to queued connection
            try:
                self._populate_table(data)
            except Exception as e:
                # catch UI update exceptions so they don't crash the app
                logging.exception("Error while populating table")
                # show brief status and continue
                self.window.statusBar().showMessage(f"UI update error: {e}")
        finally:
            try:
                self.refresh_btn.setEnabled(True)
                self.window.statusBar().clearMessage()
            except Exception:
                logging.exception("Error clearing UI state after data fetched")
            # reset backoff on success and schedule next fetch after base delay
            self._current_backoff = self._base_retry_delay
            try:
                self._schedule_next_fetch(self._base_retry_delay)
            except Exception:
                logging.exception("Failed to schedule next fetch")

    def _on_fetch_error(self, err):
        self.refresh_btn.setEnabled(True)
        self.window.statusBar().clearMessage()
        # If the error carries a status code (emitted as '...||CODE:<status>'), parse it
        status_code = None
        try:
            if isinstance(err, str) and '||CODE:' in err:
                parts = err.rsplit('||CODE:', 1)
                status_code = int(parts[1])
                err_msg = parts[0]
            else:
                err_msg = str(err)
        except Exception:
            err_msg = str(err)

        # Handle 429 (Too Many Requests) with exponential backoff and non-modal warning
        if status_code == 429:
            # increase backoff
            self._current_backoff = min(self._current_backoff * self._backoff_multiplier, self._max_backoff_ms)
            self.window.statusBar().showMessage(f"Rate limited (429). Backing off {self._current_backoff/1000:.1f}s...")
        else:
            # for other errors, show a brief status and bump backoff modestly
            self._current_backoff = min(self._current_backoff * self._backoff_multiplier, self._max_backoff_ms)
            # show a transient message (avoid modal dialogs on repeated failures)
            self.window.statusBar().showMessage(f"Failed to fetch data: {err_msg}")

        # schedule retry after current backoff interval
        self._schedule_next_fetch(self._current_backoff)

    def _fetch_market_data(self, per_page):
        resp = requests.get(self.api_url.format(per_page), timeout=10)
        resp.raise_for_status()
        return resp.json()

    def _schedule_next_fetch(self, delay_ms: int = 1000):
        """Schedule the next fetch after delay_ms milliseconds. Uses singleShot so fetches never overlap."""
        QtCore.QTimer.singleShot(delay_ms, self.refresh)

    def _populate_table(self, coins):
        # populate rows quickly without blocking: placeholders for images and sparklines
        self.table.setRowCount(len(coins))
        for row, c in enumerate(coins):
            self.table.setItem(row, 0, QtWidgets.QTableWidgetItem(str(c.get("market_cap_rank", ""))))

            # Coin (icon + name + symbol) - icon placeholder, label for name
            widget = QtWidgets.QWidget()
            h = QtWidgets.QHBoxLayout(widget)
            h.setContentsMargins(2, 2, 2, 2)
            ico_label = QtWidgets.QLabel()
            ico_label.setFixedSize(28, 28)
            ico_label.setPixmap(QtGui.QPixmap(28, 28))  # empty placeholder
            h.addWidget(ico_label)
            name_label = QtWidgets.QLabel(f"{c.get('name')} ({c.get('symbol').upper()})")
            h.addWidget(name_label)
            h.addStretch()
            self.table.setCellWidget(row, 1, widget)

            # Price
            price = c.get("current_price")
            self.table.setItem(row, 2, QtWidgets.QTableWidgetItem(f"${price:,.4f}" if price is not None else ""))

            # 24h %, 7d %
            pct24 = c.get("price_change_percentage_24h")
            pct7 = c.get("price_change_percentage_7d_in_currency")
            self._set_pct_item(row, 3, pct24)
            self._set_pct_item(row, 4, pct7)

            # Market cap, Volume, Supply
            self.table.setItem(row, 5, QtWidgets.QTableWidgetItem(self._fmt_number(c.get("market_cap"))))
            self.table.setItem(row, 6, QtWidgets.QTableWidgetItem(self._fmt_number(c.get("total_volume"))))
            supply = f"{c.get('circulating_supply'):,}" if c.get('circulating_supply') else ""
            self.table.setItem(row, 7, QtWidgets.QTableWidgetItem(supply))

            # Sparkline: draw lightweight Qt-based sparkline immediately (fast)
            prices = c.get("sparkline_in_7d", {}).get("price", [])

            # store prices for selection-based redraws
            self._row_prices[row] = prices
            # persist latest price into per-coin history file
            coin_id = c.get("id") or c.get("symbol") or c.get("name")
            try:
                latest_price = c.get("current_price") if c.get("current_price") is not None else (prices[-1] if prices else None)
            except Exception:
                latest_price = None
            if latest_price is not None and coin_id:
                safe_name = "".join(ch for ch in str(coin_id) if ch.isalnum() or ch in ('-', '_')).lower()
                file_path = self._price_dir / f"{safe_name}.json"
                try:
                    if file_path.exists():
                        with file_path.open('r', encoding='utf-8') as fh:
                            hist = json.load(fh)
                    else:
                        hist = []
                except Exception:
                    hist = []
                try:
                    # append only if different from last to avoid duplicates
                    if not hist or float(hist[-1]) != float(latest_price):
                        hist.append(float(latest_price))
                    # keep a reasonable history length
                    max_hist = 2000
                    if len(hist) > max_hist:
                        hist = hist[-max_hist:]
                    with file_path.open('w', encoding='utf-8') as fh:
                        json.dump(hist, fh)
                except Exception:
                    logging.exception(f"Failed to persist price for {coin_id}")

            # compute simple linear prediction from history (if available)
            predicted = None
            try:
                if coin_id:
                    safe_name = "".join(ch for ch in str(coin_id) if ch.isalnum() or ch in ('-', '_')).lower()
                    file_path = self._price_dir / f"{safe_name}.json"
                    if file_path.exists():
                        with file_path.open('r', encoding='utf-8') as fh:
                            hist = json.load(fh)
                        if isinstance(hist, list) and len(hist) >= 10:
                            # fit linear trend and predict next len(prices) points
                            y = np.array(hist, dtype=float)
                            x = np.arange(len(y))
                            coef = np.polyfit(x, y, 1)
                            slope, intercept = coef[0], coef[1]
                            m = len(prices) if prices else 10
                            future_x = np.arange(len(y), len(y) + m)
                            predicted = (slope * future_x + intercept).tolist()
            except Exception:
                logging.exception("Prediction failed")

            is_selected = self.table.selectionModel().isRowSelected(row, QtCore.QModelIndex())
            spark_pix = self._sparkline_pixmap_qt(prices, width=180, height=48, selected=is_selected, predicted=predicted)
            spark_label = QtWidgets.QLabel()
            if spark_pix:
                spark_label.setPixmap(spark_pix)
            self.table.setCellWidget(row, 8, spark_label)

            # start async image fetch for the icon
            img_url = c.get("image")
            runnable = ImageFetchRunnable(row, img_url, self._img_signals)
            self._threadpool.start(runnable)

        # resize after placing placeholders
        self.table.resizeRowsToContents()

    def _on_selection_changed(self):
        # redraw sparklines for visible rows when selection changes
        selected_rows = {idx.row() for idx in self.table.selectionModel().selectedRows()}
        for r in range(self.table.rowCount()):
            prices = self._row_prices.get(r, [])
            selected = (r in selected_rows)
            pix = self._sparkline_pixmap_qt(prices, width=180, height=48, selected=selected)
            widget = self.table.cellWidget(r, 8)
            if widget and isinstance(widget, QtWidgets.QLabel):
                if pix:
                    widget.setPixmap(pix)
            else:
                # if the cell widget is a container, attempt to find QLabel
                cell = self.table.cellWidget(r, 8)
                if cell:
                    for lbl in cell.findChildren(QtWidgets.QLabel):
                        if pix:
                            lbl.setPixmap(pix)
                        break
    def _on_image_ready(self, row, img_bytes):
        # convert bytes -> QImage -> QPixmap on main thread and set label
        try:
            img = QtGui.QImage.fromData(img_bytes)
            if img.isNull():
                return
            pix = QtGui.QPixmap.fromImage(img)
            # find icon label in row (first QLabel inside the cell widget)
            widget = self.table.cellWidget(row, 1)
            if not widget:
                return
            for child in widget.findChildren(QtWidgets.QLabel):
                # first label is icon by construction
                child.setPixmap(pix.scaled(28, 28, QtCore.Qt.KeepAspectRatio, QtCore.Qt.SmoothTransformation))
                break
        except Exception:
            pass

    def _on_image_failed(self, row, reason):
        # ignore or log; keep placeholder
        pass

    def _set_pct_item(self, row, col, pct):
        if pct is None:
            item = QtWidgets.QTableWidgetItem("")
        else:
            text = f"{pct:+.2f}%"
            item = QtWidgets.QTableWidgetItem(text)
            color = QtGui.QColor("#16c784") if pct > 0 else QtGui.QColor("#ea3943") if pct < 0 else QtGui.QColor("#8a8a8a")
            item.setForeground(QtGui.QBrush(color))
        item.setTextAlignment(QtCore.Qt.AlignCenter)
        self.table.setItem(row, col, item)

    def _pixmap_from_url(self, url):
        # no longer used; images are loaded asynchronously via threadpool
        return None

    def _sparkline_pixmap_qt(self, prices, width=180, height=48, selected=False, predicted=None):
        # lightweight QPainter-based sparkline (runs on main thread, faster than matplotlib)
        if not prices:
            return None
        # normalize prices
        arr = list(prices)
        if len(arr) < 2:
            return None
        w, h = width, height
        img = QtGui.QImage(w, h, QtGui.QImage.Format_ARGB32_Premultiplied)
        img.fill(QtGui.QColor(255, 255, 255, 0))  # transparent
        painter = QtGui.QPainter(img)
        painter.setRenderHint(QtGui.QPainter.Antialiasing, True)

        # compute min/max and map to points with padding
        minv, maxv = min(arr), max(arr)
        rng = maxv - minv
        left_pad = 2
        right_pad = 2
        top_pad = 2
        bottom_pad = 2
        usable_w = max(1, w - left_pad - right_pad)
        usable_h = max(1, h - top_pad - bottom_pad)

        points = []
        n = len(arr)
        for i, v in enumerate(arr):
            x = left_pad + (i / (n - 1)) * usable_w
            if rng == 0:
                y = top_pad + usable_h / 2
            else:
                y = top_pad + (1 - (v - minv) / rng) * usable_h
            points.append(QtCore.QPointF(x, y))


        # fill area under curve with translucent color
        path = QtGui.QPainterPath()
        path.moveTo(points[0])
        for p in points[1:]:
            path.lineTo(p)
        path.lineTo(points[-1].x(), h - bottom_pad)
        path.lineTo(points[0].x(), h - bottom_pad)
        path.closeSubpath()
        fill_color = QtGui.QColor("#1f77b4")
        fill_color.setAlpha(30)
        painter.fillPath(path, fill_color)

        # choose colors based on selection
        if selected:
            line_color = QtGui.QColor("white")
            border_pen = QtGui.QPen(QtGui.QColor("black"), 1.0)
        else:
            line_color = QtGui.QColor("#1f77b4")
            border_pen = None

        # draw polyline
        pen = QtGui.QPen(line_color)
        pen.setWidthF(1.0)
        painter.setPen(pen)
        painter.drawPolyline(QtGui.QPolygonF(points))

        # draw predicted series if provided (red)
        if predicted:
            try:
                pred = list(predicted)
                if len(pred) > 1:
                    # map predicted points to same coordinate system as points
                    n_pred = len(pred)
                    pred_points = []
                    # we want the predicted series to appear to the right of the existing data
                    # so map them to x positions after the existing points
                    last_x = points[-1].x()
                    step = (points[-1].x() - points[0].x()) / max(1, (len(points) - 1))
                    for i, v in enumerate(pred):
                        x = last_x + (i + 1) * step
                        if maxv == minv:
                            y = top_pad + usable_h / 2
                        else:
                            y = top_pad + (1 - (v - minv) / rng) * usable_h
                        pred_points.append(QtCore.QPointF(x, y))
                    red_pen = QtGui.QPen(QtGui.QColor("#ff3b30"))
                    red_pen.setWidthF(1.2)
                    painter.setPen(red_pen)
                    painter.drawPolyline(QtGui.QPolygonF(pred_points))
            except Exception:
                logging.exception("Failed to draw predicted sparkline")

        # draw border when selected
        if border_pen:
            painter.setPen(border_pen)
            painter.drawRect(0, 0, w - 1, h - 1)

        painter.end()
        return QtGui.QPixmap.fromImage(img)
    def _fmt_number(self, v):
        if v is None:
            return ""
        if v >= 1e12:
            return f"${v/1e12:.2f}T"
        if v >= 1e9:
            return f"${v/1e9:.2f}B"
        if v >= 1e6:
            return f"${v/1e6:.2f}M"
        return f"${v:,.0f}"

    def _filter_rows(self, text):
        text = text.lower().strip()
        for r in range(self.table.rowCount()):
            widget = self.table.cellWidget(r, 1)
            name = ""
            if widget:
                for child in widget.findChildren(QtWidgets.QLabel):
                    name = child.text().lower()
                    break
            match = (text == "") or (text in name)
            self.table.setRowHidden(r, not match)

    def display_recommendations(self, recommendations):
        dlg = QtWidgets.QDialog(self.window)
        dlg.setWindowTitle("Recommendations")
        layout = QtWidgets.QVBoxLayout(dlg)
        for rec in recommendations:
            layout.addWidget(QtWidgets.QLabel(rec))
        btn = QtWidgets.QPushButton("Close")
        btn.clicked.connect(dlg.accept)
        layout.addWidget(btn)
        dlg.exec()

    def get_user_input(self):
        text, ok = QtWidgets.QInputDialog.getText(self.window, "Input", "Enter command or symbol:")
        if ok:
            return text
        return None

if __name__ == "__main__":
    gui = GUI(per_page=50)
    sys.exit(gui.create_window())
