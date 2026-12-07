"""Платёжный шлюз: интерфейс и тестовая реализация (Adapter pattern)."""
from abc import ABC, abstractmethod
from dataclasses import dataclass


@dataclass
class PaymentResult:
    success: bool
    transaction_id: str = ""
    message: str = ""


class PaymentProvider(ABC):
    @abstractmethod
    def charge(self, order_id: int, amount: float, payer_email: str) -> PaymentResult: ...


class MockPaymentProvider(PaymentProvider):
    """Имитация платёжного шлюза для учебного проекта.

    Платёж отклоняется, если в email есть метка «+fail» (например, ivan+fail@mail.ru),
    — так можно проверить сценарий неуспешной оплаты. Остальные платежи проходят.
    """
    def charge(self, order_id: int, amount: float, payer_email: str) -> PaymentResult:
        if "+fail" in payer_email.lower():
            return PaymentResult(False, message="Платёж отклонён банком (тестовый отказ)")
        return PaymentResult(True, transaction_id=f"MOCK-{order_id}-{int(amount)}", message="Платёж принят")


payment_provider: PaymentProvider = MockPaymentProvider()
