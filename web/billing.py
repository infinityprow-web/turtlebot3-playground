"""
Stripe subscriptions: Checkout, the Customer Portal, and the webhook.

Checkout lets a visitor subscribe, the Customer Portal lets them cancel or change payment, and
the webhook records the result.

The site never sees card details; Stripe hosts those pages.
"""

from datetime import datetime, timezone
import json
import os

import stripe


class BillingNotConfigured(RuntimeError):
    pass


def _key():
    key = os.environ.get('STRIPE_SECRET_KEY')
    if not key:
        raise BillingNotConfigured('STRIPE_SECRET_KEY is not set')
    stripe.api_key = key
    return key


def checkout_url(user_id, email, customer_id, base_url):
    _key()
    price = os.environ.get('STRIPE_PRICE_ID')
    if not price:
        raise BillingNotConfigured('STRIPE_PRICE_ID is not set')
    kwargs = {'customer': customer_id} if customer_id else {'customer_email': email}
    session = stripe.checkout.Session.create(
        mode='subscription',
        line_items=[{'price': price, 'quantity': 1}],
        success_url=f'{base_url}/?billing=success',
        cancel_url=f'{base_url}/?billing=cancel',
        client_reference_id=str(user_id),
        subscription_data={'metadata': {'user_id': str(user_id)}},
        **kwargs,
    )
    return session.url


def portal_url(customer_id, base_url):
    _key()
    session = stripe.billing_portal.Session.create(customer=customer_id, return_url=f'{base_url}/')
    return session.url


def handle_webhook(store, payload, signature):
    """
    Verify and apply one Stripe event.

    Raises stripe.SignatureVerificationError for a bad signature.
    """
    _key()
    secret = os.environ.get('STRIPE_WEBHOOK_SECRET')
    if not secret:
        raise BillingNotConfigured('STRIPE_WEBHOOK_SECRET is not set')
    stripe.Webhook.construct_event(payload, signature, secret)  # raises if the signature is wrong
    event = json.loads(payload)  # verified above, so the raw JSON is safe to read as plain dicts
    kind = event['type']
    obj = event['data']['object']

    if kind == 'checkout.session.completed' and obj.get('mode') == 'subscription':
        store.save_subscription(
            int(obj['client_reference_id']),
            obj.get('customer'),
            obj.get('subscription'),
            'active',
            None,
        )
    elif kind in (
        'customer.subscription.created',
        'customer.subscription.updated',
        'customer.subscription.deleted',
    ):
        meta = obj.get('metadata') or {}
        if 'user_id' not in meta:
            return
        status = 'canceled' if kind.endswith('deleted') else obj.get('status', 'canceled')
        period_end = obj.get('current_period_end')
        if (
            period_end is None
        ):  # newer Stripe API versions put the period on each subscription item
            items = (obj.get('items') or {}).get('data') or [{}]
            period_end = items[0].get('current_period_end')
        period = datetime.fromtimestamp(period_end, tz=timezone.utc) if period_end else None
        store.save_subscription(
            int(meta['user_id']), obj.get('customer'), obj.get('id'), status, period
        )
