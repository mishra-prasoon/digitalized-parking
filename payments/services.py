import razorpay
from django.conf import settings
from django.db import transaction as db_transaction

from parking.models import Transaction
from parking.services import close_transaction
from .models import Payment


class PaymentError(Exception):
    pass


def _client():
    return razorpay.Client(auth=(settings.RAZORPAY_KEY_ID, settings.RAZORPAY_KEY_SECRET))


@db_transaction.atomic
def mark_paid_cash(transaction):
    """Fallback when Razorpay is unavailable: record a cash payment and
    close the transaction the same way a verified online payment would."""
    transaction = Transaction.objects.select_for_update().get(pk=transaction.pk)
    if transaction.status == Transaction.Status.CLOSED:
        return
    if transaction.status != Transaction.Status.AWAITING_PAYMENT:
        raise PaymentError('Transaction is not awaiting payment.')

    amount_paise = int(transaction.fee * 100)
    Payment.objects.update_or_create(
        transaction=transaction,
        defaults={
            'razorpay_order_id': 'CASH',
            'razorpay_payment_id': 'CASH',
            'razorpay_signature': '',
            'amount_paise': amount_paise,
            'status': Payment.Status.PAID,
        },
    )
    close_transaction(transaction)


@db_transaction.atomic
def create_order(transaction):
    transaction = Transaction.objects.select_for_update().get(pk=transaction.pk)
    if transaction.status != Transaction.Status.AWAITING_PAYMENT:
        raise PaymentError('Transaction is not awaiting payment.')

    amount_paise = int(transaction.fee * 100)
    existing = Payment.objects.filter(transaction=transaction).first()
    if existing and existing.razorpay_order_id and existing.razorpay_order_id != 'CASH':
        return existing, {'id': existing.razorpay_order_id}
    client = _client()
    order = client.order.create({
        'amount': amount_paise,
        'currency': 'INR',
        'receipt': f'txn-{transaction.id}',
        'payment_capture': 1,
    })

    payment, _ = Payment.objects.update_or_create(
        transaction=transaction,
        defaults={
            'razorpay_order_id': order['id'],
            'amount_paise': amount_paise,
            'status': Payment.Status.CREATED,
        },
    )
    return payment, order


def verify_and_close(transaction, razorpay_order_id, razorpay_payment_id, razorpay_signature):
    with db_transaction.atomic():
        payment, error = _verify_locked(transaction.pk, razorpay_order_id, razorpay_payment_id, razorpay_signature)
    if error:
        raise PaymentError(error)
    return payment


def _verify_locked(transaction_id, razorpay_order_id, razorpay_payment_id, razorpay_signature):
    transaction = Transaction.objects.select_for_update().get(pk=transaction_id)
    try:
        payment = transaction.payment
    except Payment.DoesNotExist:
        raise PaymentError('No payment record found for this transaction.')

    if transaction.status == Transaction.Status.CLOSED:
        return payment, None
    if transaction.status != Transaction.Status.AWAITING_PAYMENT:
        raise PaymentError("Transaction is not awaiting payment.")
    if not all((razorpay_order_id, razorpay_payment_id, razorpay_signature)):
        raise PaymentError("Payment details are incomplete.")

    if payment.razorpay_order_id != razorpay_order_id:
        raise PaymentError('Order ID mismatch.')

    client = _client()
    try:
        client.utility.verify_payment_signature({
            'razorpay_order_id': razorpay_order_id,
            'razorpay_payment_id': razorpay_payment_id,
            'razorpay_signature': razorpay_signature,
        })
    except razorpay.errors.SignatureVerificationError:
        payment.status = Payment.Status.FAILED
        payment.razorpay_payment_id = razorpay_payment_id
        payment.razorpay_signature = razorpay_signature
        payment.save()
        return payment, 'Payment signature verification failed.'

    payment.razorpay_payment_id = razorpay_payment_id
    payment.razorpay_signature = razorpay_signature
    payment.status = Payment.Status.PAID
    payment.save()

    close_transaction(transaction)
    return payment, None
