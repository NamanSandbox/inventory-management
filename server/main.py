from fastapi import FastAPI, HTTPException
from fastapi.middleware.cors import CORSMiddleware
from typing import List, Optional
from datetime import datetime, timedelta
from pydantic import BaseModel
from mock_data import inventory_items, orders, demand_forecasts, backlog_items, spending_summary, monthly_spending, category_spending, recent_transactions, purchase_orders

app = FastAPI(title="Factory Inventory Management System")

# Quarter mapping for date filtering
QUARTER_MAP = {
    'Q1-2025': ['2025-01', '2025-02', '2025-03'],
    'Q2-2025': ['2025-04', '2025-05', '2025-06'],
    'Q3-2025': ['2025-07', '2025-08', '2025-09'],
    'Q4-2025': ['2025-10', '2025-11', '2025-12']
}

# Restocking orders submitted through the app. In-memory only, like every other
# dataset here - restarting the server clears them.
restocking_orders: List[dict] = []

DATE_FORMATS = ("%Y-%m-%dT%H:%M:%S", "%Y-%m-%d")


def parse_date(value: Optional[str]) -> Optional[datetime]:
    """Parse a date string in either of the formats used across the data files."""
    if not value:
        return None
    for fmt in DATE_FORMATS:
        try:
            return datetime.strptime(value, fmt)
        except ValueError:
            continue
    return None


def compute_lead_times(order_list: list) -> tuple:
    """Average observed delivery lead time (in days) per category.

    Only Delivered orders carry an actual_delivery date, so they are the sole
    source of a *real* lead time - expected_delivery is a promise, not an
    outcome. Returns (per-category map, overall fallback) so a category with no
    delivery history still gets a sensible number instead of a KeyError.
    """
    observed = {}
    for order in order_list:
        if order.get('status') != 'Delivered':
            continue
        ordered_at = parse_date(order.get('order_date'))
        delivered_at = parse_date(order.get('actual_delivery'))
        if not ordered_at or not delivered_at:
            continue
        days = (delivered_at - ordered_at).days
        if days < 0:
            continue
        observed.setdefault(order.get('category', ''), []).append(days)

    per_category = {
        category: round(sum(days) / len(days))
        for category, days in observed.items() if days
    }
    all_days = [d for days in observed.values() for d in days]
    overall = round(sum(all_days) / len(all_days)) if all_days else 14
    return per_category, overall


CATEGORY_LEAD_TIMES, DEFAULT_LEAD_TIME = compute_lead_times(orders)


def lead_time_for(category: str) -> int:
    """Lead time for a category, falling back to the all-category average."""
    return CATEGORY_LEAD_TIMES.get(category, DEFAULT_LEAD_TIME)

def filter_by_month(items: list, month: Optional[str]) -> list:
    """Filter items by month/quarter based on order_date field"""
    if not month or month == 'all':
        return items

    if month.startswith('Q'):
        # Handle quarters
        if month in QUARTER_MAP:
            months = QUARTER_MAP[month]
            return [item for item in items if any(m in item.get('order_date', '') for m in months)]
    else:
        # Direct month match
        return [item for item in items if month in item.get('order_date', '')]

    return items

def apply_filters(items: list, warehouse: Optional[str] = None, category: Optional[str] = None,
                 status: Optional[str] = None) -> list:
    """Apply common filters to a list of items"""
    filtered = items

    if warehouse and warehouse != 'all':
        filtered = [item for item in filtered if item.get('warehouse') == warehouse]

    if category and category != 'all':
        filtered = [item for item in filtered if item.get('category', '').lower() == category.lower()]

    if status and status != 'all':
        filtered = [item for item in filtered if item.get('status', '').lower() == status.lower()]

    return filtered

# CORS middleware
app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

# Data models
class InventoryItem(BaseModel):
    id: str
    sku: str
    name: str
    category: str
    warehouse: str
    quantity_on_hand: int
    reorder_point: int
    unit_cost: float
    location: str
    last_updated: str

class Order(BaseModel):
    id: str
    order_number: str
    customer: str
    items: List[dict]
    status: str
    order_date: str
    expected_delivery: str
    total_value: float
    actual_delivery: Optional[str] = None
    warehouse: Optional[str] = None
    category: Optional[str] = None

class DemandForecast(BaseModel):
    id: str
    item_sku: str
    item_name: str
    current_demand: int
    forecasted_demand: int
    trend: str
    period: str

class BacklogItem(BaseModel):
    id: str
    order_id: str
    item_sku: str
    item_name: str
    quantity_needed: int
    quantity_available: int
    days_delayed: int
    priority: str
    has_purchase_order: Optional[bool] = False

class PurchaseOrder(BaseModel):
    id: str
    backlog_item_id: str
    supplier_name: str
    quantity: int
    unit_cost: float
    expected_delivery_date: str
    status: str
    created_date: str
    notes: Optional[str] = None

class CreatePurchaseOrderRequest(BaseModel):
    backlog_item_id: str
    supplier_name: str
    quantity: int
    unit_cost: float
    expected_delivery_date: str
    notes: Optional[str] = None

class RestockingCandidate(BaseModel):
    item_sku: str
    item_name: str
    category: str
    warehouse: str
    unit_cost: float
    quantity_on_hand: int
    reorder_point: int
    current_demand: int
    forecasted_demand: int
    shortfall: int
    below_reorder_point: bool
    lead_time_days: int
    trend: str

class RestockingOrderLine(BaseModel):
    item_sku: str
    item_name: str
    quantity: int
    unit_cost: float
    line_total: float

class RestockingOrder(BaseModel):
    id: str
    order_number: str
    created_date: str
    budget: float
    total_value: float
    lead_time_days: int
    expected_delivery_date: str
    status: str
    items: List[RestockingOrderLine]

class CreateRestockingOrderRequest(BaseModel):
    budget: float
    items: List[RestockingOrderLine]

# API endpoints
@app.get("/")
def root():
    return {"message": "Factory Inventory Management System API", "version": "1.0.0"}

@app.get("/api/inventory", response_model=List[InventoryItem])
def get_inventory(
    warehouse: Optional[str] = None,
    category: Optional[str] = None
):
    """Get all inventory items with optional filtering"""
    return apply_filters(inventory_items, warehouse, category)

@app.get("/api/inventory/{item_id}", response_model=InventoryItem)
def get_inventory_item(item_id: str):
    """Get a specific inventory item"""
    item = next((item for item in inventory_items if item["id"] == item_id), None)
    if not item:
        raise HTTPException(status_code=404, detail="Item not found")
    return item

@app.get("/api/orders", response_model=List[Order])
def get_orders(
    warehouse: Optional[str] = None,
    category: Optional[str] = None,
    status: Optional[str] = None,
    month: Optional[str] = None
):
    """Get all orders with optional filtering"""
    filtered_orders = apply_filters(orders, warehouse, category, status)
    filtered_orders = filter_by_month(filtered_orders, month)
    return filtered_orders

@app.get("/api/orders/{order_id}", response_model=Order)
def get_order(order_id: str):
    """Get a specific order"""
    order = next((order for order in orders if order["id"] == order_id), None)
    if not order:
        raise HTTPException(status_code=404, detail="Order not found")
    return order

@app.get("/api/demand", response_model=List[DemandForecast])
def get_demand_forecasts():
    """Get demand forecasts"""
    return demand_forecasts

@app.get("/api/backlog", response_model=List[BacklogItem])
def get_backlog():
    """Get backlog items with purchase order status"""
    # Add has_purchase_order flag to each backlog item
    result = []
    for item in backlog_items:
        item_dict = dict(item)
        # Check if this backlog item has a purchase order
        has_po = any(po["backlog_item_id"] == item["id"] for po in purchase_orders)
        item_dict["has_purchase_order"] = has_po
        result.append(item_dict)
    return result

@app.get("/api/dashboard/summary")
def get_dashboard_summary(
    warehouse: Optional[str] = None,
    category: Optional[str] = None,
    status: Optional[str] = None,
    month: Optional[str] = None
):
    """Get summary statistics for dashboard with optional filtering"""
    # Filter inventory
    filtered_inventory = apply_filters(inventory_items, warehouse, category)

    # Filter orders
    filtered_orders = apply_filters(orders, warehouse, category, status)
    filtered_orders = filter_by_month(filtered_orders, month)

    total_inventory_value = sum(item["quantity_on_hand"] * item["unit_cost"] for item in filtered_inventory)
    low_stock_items = len([item for item in filtered_inventory if item["quantity_on_hand"] <= item["reorder_point"]])
    pending_orders = len([order for order in filtered_orders if order["status"] in ["Processing", "Backordered"]])
    total_backlog_items = len(backlog_items)

    return {
        "total_inventory_value": round(total_inventory_value, 2),
        "low_stock_items": low_stock_items,
        "pending_orders": pending_orders,
        "total_backlog_items": total_backlog_items,
        "total_orders_value": sum(order["total_value"] for order in filtered_orders)
    }

@app.get("/api/spending/summary")
def get_spending_summary():
    """Get spending summary statistics"""
    return spending_summary

@app.get("/api/spending/monthly")
def get_monthly_spending():
    """Get monthly spending breakdown"""
    return monthly_spending

@app.get("/api/spending/categories")
def get_category_spending():
    """Get spending by category"""
    return category_spending

@app.get("/api/spending/transactions")
def get_recent_transactions():
    """Get recent transactions"""
    return recent_transactions

@app.get("/api/reports/quarterly")
def get_quarterly_reports():
    """Get quarterly performance reports"""
    # Calculate quarterly statistics from orders
    quarters = {}

    for order in orders:
        order_date = order.get('order_date', '')
        # Determine quarter
        if '2025-01' in order_date or '2025-02' in order_date or '2025-03' in order_date:
            quarter = 'Q1-2025'
        elif '2025-04' in order_date or '2025-05' in order_date or '2025-06' in order_date:
            quarter = 'Q2-2025'
        elif '2025-07' in order_date or '2025-08' in order_date or '2025-09' in order_date:
            quarter = 'Q3-2025'
        elif '2025-10' in order_date or '2025-11' in order_date or '2025-12' in order_date:
            quarter = 'Q4-2025'
        else:
            continue

        if quarter not in quarters:
            quarters[quarter] = {
                'quarter': quarter,
                'total_orders': 0,
                'total_revenue': 0,
                'delivered_orders': 0,
                'avg_order_value': 0
            }

        quarters[quarter]['total_orders'] += 1
        quarters[quarter]['total_revenue'] += order.get('total_value', 0)
        if order.get('status') == 'Delivered':
            quarters[quarter]['delivered_orders'] += 1

    # Calculate averages and fulfillment rate
    result = []
    for q, data in quarters.items():
        if data['total_orders'] > 0:
            data['avg_order_value'] = round(data['total_revenue'] / data['total_orders'], 2)
            data['fulfillment_rate'] = round((data['delivered_orders'] / data['total_orders']) * 100, 1)
        result.append(data)

    # Sort by quarter
    result.sort(key=lambda x: x['quarter'])
    return result

@app.get("/api/reports/monthly-trends")
def get_monthly_trends():
    """Get month-over-month trends"""
    months = {}

    for order in orders:
        order_date = order.get('order_date', '')
        if not order_date:
            continue

        # Extract month (format: YYYY-MM-DD)
        month = order_date[:7]  # Gets YYYY-MM

        if month not in months:
            months[month] = {
                'month': month,
                'order_count': 0,
                'revenue': 0,
                'delivered_count': 0
            }

        months[month]['order_count'] += 1
        months[month]['revenue'] += order.get('total_value', 0)
        if order.get('status') == 'Delivered':
            months[month]['delivered_count'] += 1

    # Convert to list and sort
    result = list(months.values())
    result.sort(key=lambda x: x['month'])
    return result

@app.get("/api/restocking/candidates", response_model=List[RestockingCandidate])
def get_restocking_candidates():
    """Get demand forecast items priced against current inventory.

    The forecast carries no unit cost, so it is joined to inventory on SKU to
    make budgeting possible. The join is strict - a forecast SKU with no
    inventory match is skipped rather than guessed at, since near-miss SKUs
    (FLT-405/DRV-405, MTR-304/STP-304) are genuinely different products.
    """
    inventory_by_sku = {item['sku']: item for item in inventory_items}

    candidates = []
    for forecast in demand_forecasts:
        item = inventory_by_sku.get(forecast['item_sku'])
        if not item:
            continue

        on_hand = item['quantity_on_hand']
        # Shortfall is measured against forecast demand, not the reorder point:
        # the question this page answers is "what will I run out of", not
        # "what tripped a threshold".
        shortfall = max(0, forecast['forecasted_demand'] - on_hand)

        candidates.append({
            'item_sku': item['sku'],
            'item_name': item['name'],
            'category': item['category'],
            'warehouse': item['warehouse'],
            'unit_cost': item['unit_cost'],
            'quantity_on_hand': on_hand,
            'reorder_point': item['reorder_point'],
            'current_demand': forecast['current_demand'],
            'forecasted_demand': forecast['forecasted_demand'],
            'shortfall': shortfall,
            'below_reorder_point': on_hand <= item['reorder_point'],
            'lead_time_days': lead_time_for(item['category']),
            'trend': forecast['trend']
        })

    return candidates

@app.get("/api/restocking-orders", response_model=List[RestockingOrder])
def get_restocking_orders():
    """Get all submitted restocking orders, newest first.

    Deliberately unfiltered by the global warehouse/category/status/month
    filters - a submitted order is a new artifact spanning several warehouses
    and categories, so those filters carry no meaning for it.
    """
    return list(reversed(restocking_orders))

@app.post("/api/restocking-orders", response_model=RestockingOrder, status_code=201)
def create_restocking_order(request: CreateRestockingOrderRequest):
    """Submit a restocking order."""
    if not request.items:
        raise HTTPException(
            status_code=400,
            detail="A restocking order must contain at least one item"
        )

    if any(line.quantity <= 0 for line in request.items):
        raise HTTPException(
            status_code=400,
            detail="Every line must have a quantity greater than zero"
        )

    inventory_by_sku = {item['sku']: item for item in inventory_items}
    unknown = [line.item_sku for line in request.items if line.item_sku not in inventory_by_sku]
    if unknown:
        raise HTTPException(
            status_code=400,
            detail=f"Unknown SKUs: {', '.join(unknown)}"
        )

    # Prices come from inventory, never from the request. The recommendation is
    # computed in the browser, so an unvalidated payload could otherwise store a
    # fabricated unit_cost or a line_total that disagrees with quantity x cost.
    priced_items = []
    for line in request.items:
        unit_cost = inventory_by_sku[line.item_sku]['unit_cost']
        priced_items.append({
            'item_sku': line.item_sku,
            'item_name': inventory_by_sku[line.item_sku]['name'],
            'quantity': line.quantity,
            'unit_cost': unit_cost,
            'line_total': round(line.quantity * unit_cost, 2)
        })

    total_value = round(sum(item['line_total'] for item in priced_items), 2)

    # The budget is the whole point of the feature, so an order that exceeds it
    # is rejected rather than quietly stored. Tolerance absorbs float rounding.
    if total_value > request.budget + 0.01:
        raise HTTPException(
            status_code=400,
            detail=f"Order total {total_value} exceeds the budget of {request.budget}"
        )

    # The whole order lands when its slowest line lands, so the order-level
    # lead time is the max across lines, not the average.
    lead_time_days = max(
        lead_time_for(inventory_by_sku[line.item_sku]['category'])
        for line in request.items
    )

    created_at = datetime.now()
    order = {
        'id': str(len(restocking_orders) + 1),
        'order_number': f"RO-{len(restocking_orders) + 1:04d}",
        'created_date': created_at.strftime("%Y-%m-%dT%H:%M:%S"),
        'budget': request.budget,
        'total_value': total_value,
        'lead_time_days': lead_time_days,
        'expected_delivery_date': (created_at + timedelta(days=lead_time_days)).strftime("%Y-%m-%d"),
        'status': 'Submitted',
        'items': priced_items
    }
    restocking_orders.append(order)
    return order

if __name__ == "__main__":
    import uvicorn
    uvicorn.run(app, host="0.0.0.0", port=8001)
