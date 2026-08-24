<template>
  <div class="restocking">
    <div class="page-header">
      <h2>{{ t('restocking.title') }}</h2>
      <p>{{ t('restocking.description') }}</p>
    </div>

    <div v-if="loading" class="loading">{{ t('common.loading') }}</div>
    <div v-else-if="error" class="error">{{ error }}</div>
    <div v-else>
      <!-- Budget control -->
      <div class="card">
        <div class="budget-control">
          <div class="budget-display">
            <div class="stat-label">{{ t('restocking.availableBudget') }}</div>
            <div class="budget-amount">{{ formatCurrency(budget) }}</div>
          </div>
          <div class="slider-wrap">
            <input
              v-model.number="budget"
              class="budget-slider"
              type="range"
              min="0"
              max="75000"
              step="500"
              :aria-label="t('restocking.availableBudget')"
            />
            <div class="slider-scale">
              <span>{{ formatCurrency(0) }}</span>
              <span>{{ formatCurrency(75000) }}</span>
            </div>
          </div>
        </div>
        <p class="budget-help">{{ t('restocking.budgetHelp') }}</p>
      </div>

      <!-- Allocation summary -->
      <div class="stats-grid">
        <div class="stat-card info">
          <div class="stat-label">{{ t('restocking.budgetAllocated') }}</div>
          <div class="stat-value">{{ formatCurrency(totalAllocated) }}</div>
        </div>
        <div class="stat-card">
          <div class="stat-label">{{ t('restocking.budgetRemaining') }}</div>
          <div class="stat-value">{{ formatCurrency(remainingBudget) }}</div>
        </div>
        <div class="stat-card success">
          <div class="stat-label">{{ t('restocking.itemsRecommended') }}</div>
          <div class="stat-value">{{ itemCount }}</div>
        </div>
        <div class="stat-card">
          <div class="stat-label">{{ t('restocking.unitsRecommended') }}</div>
          <div class="stat-value">{{ totalUnits.toLocaleString() }}</div>
        </div>
      </div>

      <!-- Recommended order -->
      <div class="card">
        <div class="card-header">
          <h3 class="card-title">{{ t('restocking.recommendedOrder') }}</h3>
          <button
            class="place-order-btn"
            :disabled="!canPlaceOrder"
            @click="placeOrder"
          >
            {{ submitting ? t('restocking.placingOrder') : t('restocking.placeOrder') }}
          </button>
        </div>

        <div v-if="successMessage" class="submit-success">{{ successMessage }}</div>
        <div v-if="submitError" class="error">{{ submitError }}</div>

        <div v-if="!hasShortfallCandidates" class="empty-state">
          {{ t('restocking.fullyStocked') }}
        </div>
        <div v-else-if="recommendedLines.length === 0" class="empty-state">
          {{ t('restocking.noRecommendations') }}
        </div>
        <div v-else class="table-container">
          <table class="restocking-table">
            <thead>
              <tr>
                <th>{{ t('restocking.table.sku') }}</th>
                <th>{{ t('restocking.table.itemName') }}</th>
                <th>{{ t('restocking.table.category') }}</th>
                <th>{{ t('restocking.table.warehouse') }}</th>
                <th class="num">{{ t('restocking.table.onHand') }}</th>
                <th class="num">{{ t('restocking.table.reorderPoint') }}</th>
                <th class="num">{{ t('restocking.table.forecastedDemand') }}</th>
                <th class="num">{{ t('restocking.table.shortfall') }}</th>
                <th class="num">{{ t('restocking.table.orderQty') }}</th>
                <th class="num">{{ t('restocking.table.unitCost') }}</th>
                <th class="num">{{ t('restocking.table.lineTotal') }}</th>
                <th>{{ t('restocking.table.leadTime') }}</th>
              </tr>
            </thead>
            <tbody>
              <tr v-for="line in recommendedLines" :key="line.item_sku">
                <td><strong>{{ line.item_sku }}</strong></td>
                <td>
                  {{ translateProductName(line.item_name) }}
                  <span v-if="line.below_reorder_point" class="badge danger row-flag">
                    {{ t('restocking.belowReorderPoint') }}
                  </span>
                </td>
                <td>{{ line.category }}</td>
                <td>{{ translateWarehouse(line.warehouse) }}</td>
                <td class="num">{{ line.quantity_on_hand.toLocaleString() }}</td>
                <td class="num">{{ line.reorder_point.toLocaleString() }}</td>
                <td class="num">{{ line.forecasted_demand.toLocaleString() }}</td>
                <td class="num">{{ line.shortfall.toLocaleString() }}</td>
                <td class="num"><strong>{{ line.quantity.toLocaleString() }}</strong></td>
                <td class="num">{{ formatCurrencyPrecise(line.unit_cost) }}</td>
                <td class="num"><strong>{{ formatCurrencyPrecise(line.line_total) }}</strong></td>
                <td>{{ t('restocking.days', { count: line.lead_time_days }) }}</td>
              </tr>
            </tbody>
          </table>
        </div>

        <!-- Candidates the budget could not meaningfully fill -->
        <div v-if="notCoveredItems.length > 0" class="not-covered">
          <div class="not-covered-title">{{ t('restocking.notCovered') }}</div>
          <ul class="not-covered-list">
            <li v-for="item in notCoveredItems" :key="item.item_sku">
              <span class="nc-sku">{{ item.item_sku }}</span>
              <span class="nc-name">{{ translateProductName(item.item_name) }}</span>
              <span class="nc-meta">
                {{ t('restocking.table.shortfall') }}: {{ item.shortfall.toLocaleString() }}
                &middot; {{ formatCurrencyPrecise(item.unit_cost) }}
              </span>
            </li>
          </ul>
        </div>
      </div>
    </div>
  </div>
</template>

<script>
import { ref, computed, onMounted } from 'vue'
import { api } from '../api'
import { useI18n } from '../composables/useI18n'
import { formatCurrency as formatCurrencyUtil, formatCurrencyWithDecimals } from '../utils/currency'

// A line is only worth ordering if it closes at least this much of the shortfall.
// Without it the last few dollars of a budget buy a token 1-unit tail that costs a
// purchase order but does not move the stock position.
const MIN_MEANINGFUL_FILL_RATIO = 0.25

export default {
  name: 'Restocking',
  setup() {
    const { t, currentCurrency, translateProductName, translateWarehouse } = useI18n()

    const loading = ref(true)
    const error = ref(null)
    const candidates = ref([])

    const budget = ref(25000)

    const submitting = ref(false)
    const successMessage = ref('')
    const submitError = ref('')

    // This page deliberately ignores the global FilterBar: the restocking
    // endpoints are unfiltered by design, so useFilters() is not used here.
    const loadCandidates = async () => {
      try {
        loading.value = true
        error.value = null
        candidates.value = await api.getRestockingCandidates()
      } catch (err) {
        error.value = 'Failed to load restocking candidates: ' + err.message
        console.error('Restocking load error:', err)
      } finally {
        loading.value = false
      }
    }

    // Only items that are actually short can be restocked.
    const shortfallCandidates = computed(() =>
      candidates.value.filter(c => c.shortfall > 0)
    )

    const hasShortfallCandidates = computed(() => shortfallCandidates.value.length > 0)

    // The allocation is a computed rather than a server round-trip per slider tick:
    // the server already did the expensive join (demand forecast + inventory + pricing),
    // so what is left is arithmetic over ~10 rows. Keeping it local makes the slider
    // feel instant and avoids a request storm while the user drags it.
    const allocation = computed(() => {
      // Ranking: items already below their reorder point come first because they are
      // the operational emergencies; then the biggest shortfalls, because they carry
      // the most stockout risk; unit cost ascending is only a tiebreak so the order is
      // deterministic (and cheaper) when two items are otherwise equal.
      const ranked = shortfallCandidates.value.slice().sort((a, b) => {
        if (a.below_reorder_point !== b.below_reorder_point) {
          return a.below_reorder_point ? -1 : 1
        }
        if (b.shortfall !== a.shortfall) {
          return b.shortfall - a.shortfall
        }
        return a.unit_cost - b.unit_cost
      })

      const lines = []
      const notCovered = []
      let remaining = budget.value

      for (const candidate of ranked) {
        const affordableUnits = candidate.unit_cost > 0
          ? Math.floor(remaining / candidate.unit_cost)
          : 0
        const quantity = Math.min(candidate.shortfall, affordableUnits)
        const minimumFill = Math.ceil(candidate.shortfall * MIN_MEANINGFUL_FILL_RATIO)

        if (quantity < minimumFill) {
          notCovered.push(candidate)
          // Keep walking the rest of the list: skipping an expensive item leaves budget
          // that a cheaper item further down can still use in full.
          continue
        }

        // Round to cents so repeated float subtraction does not drift the remainder.
        const lineTotal = Math.round(quantity * candidate.unit_cost * 100) / 100
        remaining = Math.round((remaining - lineTotal) * 100) / 100
        lines.push({ ...candidate, quantity, line_total: lineTotal })
      }

      const allocated = Math.round((budget.value - remaining) * 100) / 100

      return { lines, notCovered, remaining, allocated }
    })

    const recommendedLines = computed(() => allocation.value.lines)
    const notCoveredItems = computed(() => allocation.value.notCovered)
    const totalAllocated = computed(() => allocation.value.allocated)
    const remainingBudget = computed(() => allocation.value.remaining)
    const itemCount = computed(() => allocation.value.lines.length)
    const totalUnits = computed(() =>
      allocation.value.lines.reduce((sum, line) => sum + line.quantity, 0)
    )

    const canPlaceOrder = computed(() => recommendedLines.value.length > 0 && !submitting.value)

    const placeOrder = async () => {
      // Guard as well as :disabled - a queued click must not double-submit.
      if (!canPlaceOrder.value) return

      submitting.value = true
      successMessage.value = ''
      submitError.value = ''

      try {
        const payload = {
          budget: budget.value,
          items: recommendedLines.value.map(line => ({
            item_sku: line.item_sku,
            item_name: line.item_name,
            quantity: line.quantity,
            unit_cost: line.unit_cost,
            line_total: line.line_total
          }))
        }
        const order = await api.createRestockingOrder(payload)
        successMessage.value = t('restocking.orderPlaced', { orderNumber: order.order_number })
      } catch (err) {
        submitError.value = t('restocking.orderFailed')
        console.error('Restocking order error:', err)
      } finally {
        submitting.value = false
      }
    }

    // Convert through the currency util so JPY shows converted yen, not a swapped glyph.
    const formatCurrency = (value) => formatCurrencyUtil(value, currentCurrency.value)
    const formatCurrencyPrecise = (value) =>
      formatCurrencyWithDecimals(value, currentCurrency.value, 2)

    onMounted(loadCandidates)

    return {
      t,
      loading,
      error,
      budget,
      submitting,
      successMessage,
      submitError,
      hasShortfallCandidates,
      recommendedLines,
      notCoveredItems,
      totalAllocated,
      remainingBudget,
      itemCount,
      totalUnits,
      canPlaceOrder,
      placeOrder,
      formatCurrency,
      formatCurrencyPrecise,
      translateProductName,
      translateWarehouse
    }
  }
}
</script>

<style scoped>
.budget-control {
  display: flex;
  align-items: center;
  gap: 2rem;
  flex-wrap: wrap;
}

.budget-display {
  min-width: 220px;
}

.budget-amount {
  font-size: 2.25rem;
  font-weight: 700;
  color: #0f172a;
  letter-spacing: -0.025em;
}

.slider-wrap {
  flex: 1;
  min-width: 260px;
}

.slider-scale {
  display: flex;
  justify-content: space-between;
  margin-top: 0.5rem;
  font-size: 0.75rem;
  color: #64748b;
}

.budget-help {
  margin-top: 1rem;
  color: #64748b;
  font-size: 0.875rem;
}

/* Range input: browsers give no usable default, so track and thumb are both
   drawn from scratch and repeated per vendor prefix (WebKit and Gecko do not
   accept a shared selector list - one unknown pseudo-element drops the rule). */
.budget-slider {
  -webkit-appearance: none;
  appearance: none;
  width: 100%;
  height: 6px;
  border-radius: 999px;
  background: #e2e8f0;
  outline: none;
  cursor: pointer;
  margin: 0;
}

.budget-slider::-webkit-slider-thumb {
  -webkit-appearance: none;
  appearance: none;
  width: 20px;
  height: 20px;
  border-radius: 50%;
  background: #3b82f6;
  border: 2px solid white;
  box-shadow: 0 1px 3px rgba(15, 23, 42, 0.3);
  cursor: pointer;
  transition: background 0.15s ease;
}

.budget-slider::-webkit-slider-thumb:hover {
  background: #2563eb;
}

.budget-slider::-moz-range-track {
  height: 6px;
  border-radius: 999px;
  background: #e2e8f0;
  border: none;
}

.budget-slider::-moz-range-thumb {
  width: 20px;
  height: 20px;
  border-radius: 50%;
  background: #3b82f6;
  border: 2px solid white;
  box-shadow: 0 1px 3px rgba(15, 23, 42, 0.3);
  cursor: pointer;
  transition: background 0.15s ease;
}

.budget-slider::-moz-range-thumb:hover {
  background: #2563eb;
}

.budget-slider:focus-visible {
  box-shadow: 0 0 0 3px rgba(59, 130, 246, 0.25);
}

.place-order-btn {
  background: #3b82f6;
  color: white;
  border: none;
  border-radius: 8px;
  padding: 0.625rem 1.25rem;
  font-size: 0.875rem;
  font-weight: 600;
  font-family: inherit;
  cursor: pointer;
  transition: background 0.15s ease;
}

.place-order-btn:hover:not(:disabled) {
  background: #2563eb;
}

.place-order-btn:disabled {
  background: #e2e8f0;
  color: #94a3b8;
  cursor: not-allowed;
}

.submit-success {
  background: #d1fae5;
  border: 1px solid #a7f3d0;
  color: #065f46;
  padding: 0.75rem 1rem;
  border-radius: 8px;
  margin-bottom: 1rem;
  font-size: 0.875rem;
  font-weight: 600;
}

.empty-state {
  padding: 2rem;
  text-align: center;
  color: #64748b;
  font-size: 0.938rem;
}

.restocking-table .num {
  text-align: right;
}

.row-flag {
  margin-left: 0.5rem;
  vertical-align: middle;
}

.not-covered {
  margin-top: 1.25rem;
  padding-top: 1rem;
  border-top: 1px solid #e2e8f0;
  opacity: 0.7;
}

.not-covered-title {
  font-size: 0.75rem;
  font-weight: 600;
  text-transform: uppercase;
  letter-spacing: 0.05em;
  color: #64748b;
  margin-bottom: 0.625rem;
}

.not-covered-list {
  list-style: none;
  display: flex;
  flex-direction: column;
  gap: 0.375rem;
}

.not-covered-list li {
  display: flex;
  align-items: baseline;
  gap: 0.75rem;
  font-size: 0.813rem;
  color: #64748b;
}

.nc-sku {
  font-weight: 600;
  color: #475569;
  min-width: 80px;
}

.nc-name {
  flex: 1;
}

.nc-meta {
  color: #94a3b8;
}
</style>
