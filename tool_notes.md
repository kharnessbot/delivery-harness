# Notes on the client systems' tools
From the published guide "Factory contract v1 & schema guide". These are facts about the tools, not rules of any client.

- helpdesk_get_ticket returns {ticket_id, ticket, text, replies, merged_into}. The customer's message is the top-level `text`; `ticket.text` is usually empty.
- helpdesk_set_status: waiting_on_customer, with_person, solved. helpdesk_customer_returns takes (customer, days).
- payments_get_order: each line has paid, list_price, kit parts, final_sale, refunded, remaining; the order has gift and dispute_open. Amounts are US cents.
- payments_find_orders takes a customer id or an email. payments_refund pays one line; more than the line's `remaining` is refused. It cannot be undone and settles about 30 virtual minutes later.
- payments_replacement answers the error out_of_stock when none is left.
- teamchat_request_approval is decided about 20 virtual minutes later. Channel names are given without "#"; "#name" answers channel_unknown.
- policy_list and policy_read show the client's policy pages.
- Every tool that changes something takes idempotency_key. Temporary errors (503) happen: the same call can be sent again.
