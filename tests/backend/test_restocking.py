"""
Tests for restocking API endpoints.
"""
import pytest


class TestRestockingCandidateEndpoints:
    """Test suite for the restocking candidates endpoint."""

    def test_get_all_restocking_candidates(self, client):
        """Test getting all restocking candidates."""
        response = client.get("/api/restocking/candidates")
        assert response.status_code == 200

        data = response.json()
        assert isinstance(data, list)
        assert len(data) > 0

        first_candidate = data[0]
        assert "item_sku" in first_candidate
        assert "item_name" in first_candidate
        assert "category" in first_candidate
        assert "warehouse" in first_candidate
        assert "unit_cost" in first_candidate
        assert "quantity_on_hand" in first_candidate
        assert "reorder_point" in first_candidate
        assert "shortfall" in first_candidate
        assert "below_reorder_point" in first_candidate
        assert "lead_time_days" in first_candidate
        assert "trend" in first_candidate

    def test_every_demand_forecast_sku_is_priced(self, client):
        """Test that every demand forecast SKU resolves to an inventory item.

        Regression test: the forecast and inventory data files previously used
        two unrelated SKU namespaces, so only 1 of 9 forecasts could be priced
        and the budget recommendation was effectively empty.
        """
        demand_response = client.get("/api/demand")
        forecasts = demand_response.json()

        candidates_response = client.get("/api/restocking/candidates")
        candidates = candidates_response.json()

        assert len(candidates) == len(forecasts)

        candidate_skus = {c["item_sku"] for c in candidates}
        for forecast in forecasts:
            assert forecast["item_sku"] in candidate_skus

    def test_candidate_names_match_inventory(self, client):
        """Test that candidate names come from inventory, not the forecast."""
        inventory_response = client.get("/api/inventory")
        inventory_by_sku = {i["sku"]: i for i in inventory_response.json()}

        response = client.get("/api/restocking/candidates")
        data = response.json()

        for candidate in data:
            assert candidate["item_sku"] in inventory_by_sku
            item = inventory_by_sku[candidate["item_sku"]]
            assert candidate["item_name"] == item["name"]
            assert candidate["category"] == item["category"]
            assert candidate["warehouse"] == item["warehouse"]
            assert abs(candidate["unit_cost"] - item["unit_cost"]) < 0.01

    def test_candidate_value_types(self, client):
        """Test that candidate numeric fields have correct types and ranges."""
        response = client.get("/api/restocking/candidates")
        data = response.json()

        for candidate in data:
            assert isinstance(candidate["quantity_on_hand"], int)
            assert isinstance(candidate["reorder_point"], int)
            assert isinstance(candidate["shortfall"], int)
            assert isinstance(candidate["lead_time_days"], int)
            assert isinstance(candidate["below_reorder_point"], bool)
            assert isinstance(candidate["unit_cost"], (int, float))
            assert candidate["unit_cost"] > 0
            assert candidate["shortfall"] >= 0

    def test_candidate_shortfall_calculation(self, client):
        """Test that shortfall equals forecasted demand minus stock on hand."""
        response = client.get("/api/restocking/candidates")
        data = response.json()

        for candidate in data:
            expected = max(
                0, candidate["forecasted_demand"] - candidate["quantity_on_hand"]
            )
            assert candidate["shortfall"] == expected

    def test_candidate_below_reorder_point_flag(self, client):
        """Test that the below_reorder_point flag matches the stock levels."""
        response = client.get("/api/restocking/candidates")
        data = response.json()

        for candidate in data:
            expected = candidate["quantity_on_hand"] <= candidate["reorder_point"]
            assert candidate["below_reorder_point"] == expected

    def test_candidate_lead_times_are_plausible(self, client):
        """Test that derived lead times fall in a sensible range."""
        response = client.get("/api/restocking/candidates")
        data = response.json()

        for candidate in data:
            assert 1 <= candidate["lead_time_days"] <= 30

    def test_candidate_lead_time_matches_category_history(self, client):
        """Test that lead time is the average of delivered orders in that category."""
        from datetime import datetime

        orders_response = client.get("/api/orders")
        orders = orders_response.json()

        observed = {}
        for order in orders:
            if order["status"] != "Delivered" or not order.get("actual_delivery"):
                continue
            ordered_at = datetime.strptime(order["order_date"], "%Y-%m-%dT%H:%M:%S")
            delivered_at = datetime.strptime(
                order["actual_delivery"], "%Y-%m-%dT%H:%M:%S"
            )
            observed.setdefault(order["category"], []).append(
                (delivered_at - ordered_at).days
            )

        response = client.get("/api/restocking/candidates")
        for candidate in response.json():
            days = observed.get(candidate["category"])
            if days:
                assert candidate["lead_time_days"] == round(sum(days) / len(days))


class TestRestockingOrderEndpoints:
    """Test suite for submitting and listing restocking orders."""

    def _valid_payload(self, client, budget=25000.0):
        """Build a submittable order from the first candidate with a shortfall."""
        response = client.get("/api/restocking/candidates")
        candidates = [c for c in response.json() if c["shortfall"] > 0]
        assert len(candidates) > 0

        candidate = candidates[0]
        quantity = min(candidate["shortfall"], 5)
        return {
            "budget": budget,
            "items": [
                {
                    "item_sku": candidate["item_sku"],
                    "item_name": candidate["item_name"],
                    "quantity": quantity,
                    "unit_cost": candidate["unit_cost"],
                    "line_total": round(quantity * candidate["unit_cost"], 2),
                }
            ],
        }

    def test_get_all_restocking_orders(self, client):
        """Test getting all submitted restocking orders."""
        response = client.get("/api/restocking-orders")
        assert response.status_code == 200
        assert isinstance(response.json(), list)

    def test_create_restocking_order(self, client):
        """Test submitting a restocking order."""
        payload = self._valid_payload(client)

        response = client.post("/api/restocking-orders", json=payload)
        assert response.status_code == 201

        order = response.json()
        assert "id" in order
        assert order["order_number"].startswith("RO-")
        assert order["status"] == "Submitted"
        assert order["budget"] == payload["budget"]
        assert len(order["items"]) == 1
        assert order["items"][0]["item_sku"] == payload["items"][0]["item_sku"]

    def test_create_restocking_order_total_calculation(self, client):
        """Test that the order total matches the sum of its lines."""
        payload = self._valid_payload(client)

        response = client.post("/api/restocking-orders", json=payload)
        order = response.json()

        calculated_total = sum(
            item["quantity"] * item["unit_cost"] for item in order["items"]
        )
        assert abs(order["total_value"] - calculated_total) < 0.01

    def test_create_restocking_order_sets_delivery_dates(self, client):
        """Test that a submitted order carries a lead time and delivery date."""
        payload = self._valid_payload(client)

        response = client.post("/api/restocking-orders", json=payload)
        order = response.json()

        assert isinstance(order["lead_time_days"], int)
        assert order["lead_time_days"] > 0
        assert "2025-" in order["created_date"] or "-" in order["created_date"]
        assert "T" in order["created_date"]
        assert len(order["expected_delivery_date"]) == 10

    def test_submitted_order_appears_in_list(self, client):
        """Test that a submitted order is retrievable afterwards."""
        payload = self._valid_payload(client)

        create_response = client.post("/api/restocking-orders", json=payload)
        created = create_response.json()

        list_response = client.get("/api/restocking-orders")
        assert list_response.status_code == 200

        order_numbers = [o["order_number"] for o in list_response.json()]
        assert created["order_number"] in order_numbers

    def test_restocking_orders_are_newest_first(self, client):
        """Test that the list returns the most recently submitted order first."""
        client.post("/api/restocking-orders", json=self._valid_payload(client))
        second = client.post(
            "/api/restocking-orders", json=self._valid_payload(client)
        ).json()

        response = client.get("/api/restocking-orders")
        orders = response.json()

        assert orders[0]["order_number"] == second["order_number"]

    def test_create_restocking_order_empty_items(self, client):
        """Test that an order with no items is rejected."""
        response = client.post(
            "/api/restocking-orders", json={"budget": 1000.0, "items": []}
        )
        assert response.status_code == 400

        data = response.json()
        assert "detail" in data
        assert "at least one item" in data["detail"].lower()

    def test_create_restocking_order_zero_quantity(self, client):
        """Test that a line with zero quantity is rejected."""
        payload = self._valid_payload(client)
        payload["items"][0]["quantity"] = 0

        response = client.post("/api/restocking-orders", json=payload)
        assert response.status_code == 400

        data = response.json()
        assert "detail" in data
        assert "quantity" in data["detail"].lower()

    def test_create_restocking_order_unknown_sku(self, client):
        """Test that a line referencing an unknown SKU is rejected."""
        payload = self._valid_payload(client)
        payload["items"][0]["item_sku"] = "NOPE-999"

        response = client.post("/api/restocking-orders", json=payload)
        assert response.status_code == 400

        data = response.json()
        assert "detail" in data
        assert "NOPE-999" in data["detail"]

    def test_create_restocking_order_missing_fields(self, client):
        """Test that a malformed payload fails validation."""
        response = client.post("/api/restocking-orders", json={"budget": 1000.0})
        assert response.status_code == 422

    def test_unit_cost_is_taken_from_inventory_not_request(self, client):
        """Test that a fabricated unit_cost in the request is ignored.

        The recommendation is computed client-side, so the server must not
        trust prices it is handed.
        """
        inventory_response = client.get("/api/inventory")
        item = next(
            i for i in inventory_response.json() if i["sku"] == "PCB-002"
        )

        payload = {
            "budget": 100000.0,
            "items": [
                {
                    "item_sku": "PCB-002",
                    "item_name": "Dual Layer PCB Assembly",
                    "quantity": 2,
                    "unit_cost": 0.01,
                    "line_total": 0.02,
                }
            ],
        }

        response = client.post("/api/restocking-orders", json=payload)
        assert response.status_code == 201

        line = response.json()["items"][0]
        assert abs(line["unit_cost"] - item["unit_cost"]) < 0.01
        assert abs(line["line_total"] - 2 * item["unit_cost"]) < 0.01

    def test_line_total_is_recomputed(self, client):
        """Test that an inconsistent line_total is replaced, not stored."""
        payload = {
            "budget": 100000.0,
            "items": [
                {
                    "item_sku": "PCB-002",
                    "item_name": "Dual Layer PCB Assembly",
                    "quantity": 2,
                    "unit_cost": 29.99,
                    "line_total": 999999.0,
                }
            ],
        }

        response = client.post("/api/restocking-orders", json=payload)
        assert response.status_code == 201

        order = response.json()
        assert order["items"][0]["line_total"] < 1000
        assert abs(order["total_value"] - order["items"][0]["line_total"]) < 0.01

    def test_order_total_cannot_exceed_budget(self, client):
        """Test that an order costing more than its budget is rejected."""
        payload = {
            "budget": 50.0,
            "items": [
                {
                    "item_sku": "SRV-302",
                    "item_name": "Standard Servo Motor",
                    "quantity": 20,
                    "unit_cost": 725.0,
                    "line_total": 14500.0,
                }
            ],
        }

        response = client.post("/api/restocking-orders", json=payload)
        assert response.status_code == 400

        data = response.json()
        assert "detail" in data
        assert "budget" in data["detail"].lower()

    def test_item_name_is_taken_from_inventory(self, client):
        """Test that the stored item name comes from inventory."""
        payload = {
            "budget": 100000.0,
            "items": [
                {
                    "item_sku": "PCB-002",
                    "item_name": "Totally Wrong Name",
                    "quantity": 1,
                    "unit_cost": 29.99,
                    "line_total": 29.99,
                }
            ],
        }

        response = client.post("/api/restocking-orders", json=payload)
        assert response.status_code == 201
        assert response.json()["items"][0]["item_name"] == "Dual Layer PCB Assembly"
