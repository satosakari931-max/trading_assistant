class SimpleMovingAverage:
    def __init__(self, window_size):
        self.window_size = window_size

    def calculate_sma(self, prices):
        if len(prices) < self.window_size:
            return None
        return sum(prices[-self.window_size:]) / self.window_size

    def generate_signals(self, prices):
        signals = []
        for i in range(len(prices)):
            if i < self.window_size:
                signals.append(None)
            else:
                sma = self.calculate_sma(prices[:i+1])
                if prices[i] > sma:
                    signals.append('buy')
                elif prices[i] < sma:
                    signals.append('sell')
                else:
                    signals.append('hold')
        return signals