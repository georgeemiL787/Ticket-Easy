# V5 addendum — the retrieval boundary (V-01)

The V4 investigation (`CROSS_CUSTOMER_ORDER_ACCESS_INVESTIGATION.md`) is preserved unchanged. It documented two
residuals at the data-access boundary:

1. `sql_shop.py::order()` selected by order id with no customer/tenant predicate; the ownership check ran above
   the query, so the record was fetched and then withheld.
2. A call with no usable acting identity was classified `unverified` rather than refused at the boundary.

V5 closes both in `services/agent/src/agent_service/adapters/simulated/`:

- `shop_backend.py::order(order_id, actor)` compares the actor's customer id inside the lookup and returns `None`
  for a foreign/unscoped caller; `order_owner(order_id)` returns only the owner id.
- `sql_shop.py::order(order_id, actor)` adds `AND o.customer_id = ?` to the payload query (and the tenant
  predicate); `order_owner()` runs only `SELECT customer_id FROM orders`.
- `shop.py::_ownership()` refuses a missing actor, a missing acting tenant, or an actor that is not a customer of
  this shop with `IDENTITY_REQUIRED` before any lookup; `OWNERSHIP_EXEMPT` stays `{"verify_customer"}`, and a
  foreign target still answers like a missing one (`OWNERSHIP_DENIED`, opaque).
- `list_customer_orders` refuses an argument that names another customer.

The independent witnesses are in `tests/adversarial/test_order_retrieval_scope.py` (53 tests): a `Backend` spy
(zero payload queries for a foreign target), the SQLite trace callback (only `SELECT customer_id FROM orders` for
a foreign attempt; every payload query carries the actor's customer id), and the shop audit rows. The V4 39-test
ownership matrix runs alongside it.

The V5 commit is `79aad2f`; the detailed verification is in `Docs/reports/security_v5/V5_SECURITY_REMEDIATION_REPORT.md`
and `vulnerability_register.md`.
