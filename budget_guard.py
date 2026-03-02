import json

class BudgetGuard:
    def __init__(self, max_tokens: int, alert_threshold: float):
        self.max_tokens = max_tokens
        self.alert_threshold = alert_threshold
        self.total_tokens_in = 0
        self.total_tokens_out = 0
        self.is_exhausted = False

    def update(self, tokens_in: int, tokens_out: int):
        self.total_tokens_in += tokens_in
        self.total_tokens_out += tokens_out
        
        current_total = self.total_tokens_in + self.total_tokens_out
        if current_total >= self.max_tokens:
            self.is_exhausted = True

    def needs_compression(self) -> bool:
        """アラートしきい値を超えているか判定"""
        current_total = self.total_tokens_in + self.total_tokens_out
        return current_total > (self.max_tokens * self.alert_threshold)

    def get_status_report(self) -> str:
        current_total = self.total_tokens_in + self.total_tokens_out
        percentage = (current_total / self.max_tokens) * 100
        return f"Budget Status: {current_total}/{self.max_tokens} tokens ({percentage:.1f}%)"
