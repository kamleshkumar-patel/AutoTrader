"""Position availability calculations for CNC exits."""

from dataclasses import dataclass


class PortfolioUncertainError(ValueError):
    """The broker snapshot cannot safely establish an available long quantity."""


@dataclass(frozen=True, slots=True)
class PositionSnapshot:
    exchange: str
    symbol: str
    settled_quantity: int
    t1_quantity: int
    holding_used_quantity: int
    cnc_day_net_quantity: int
    open_sell_remaining: int
    unsubmitted_exit_reservations: int = 0
    complete: bool = True

    def available_long_quantity(self) -> int:
        if not self.complete:
            raise PortfolioUncertainError("broker position snapshot is incomplete")
        quantities = (
            self.settled_quantity,
            self.t1_quantity,
            self.holding_used_quantity,
            self.open_sell_remaining,
            self.unsubmitted_exit_reservations,
        )
        if any(value < 0 for value in quantities):
            raise PortfolioUncertainError("broker position snapshot contains a negative quantity")
        if self.cnc_day_net_quantity < -self.holding_used_quantity:
            raise PortfolioUncertainError("CNC net quantity conflicts with used holding quantity")
        gross_long = max(
            0,
            self.settled_quantity
            + self.t1_quantity
            - self.holding_used_quantity
            + max(0, self.cnc_day_net_quantity),
        )
        # Submitted reservations belong in the broker's open-order remainder;
        # only approvals/work not yet visible to the broker are counted here.
        reserved = self.open_sell_remaining + self.unsubmitted_exit_reservations
        return max(0, gross_long - reserved)

