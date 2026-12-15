// Dynamic Financial & Revenue API Service
import { authFetch } from './api';

const API_BASE_URL = import.meta.env?.VITE_API_BASE_URL ?? '';

const FETCH_TIMEOUT_MS = 15000;

async function request(url, options = {}) {
  const controller = new AbortController();
  const id = setTimeout(() => controller.abort(), options.timeoutMs || FETCH_TIMEOUT_MS);
  try {
    const res = await authFetch(`${API_BASE_URL}${url}`, {
      ...options,
      signal: controller.signal,
      headers: {
        'Accept': 'application/json',
        'Content-Type': 'application/json',
        ...options.headers,
      },
    });
    clearTimeout(id);
    if (!res.ok) {
      const err = await res.json().catch(() => ({}));
      throw new Error(err.detail || `HTTP ${res.status}: ${res.statusText}`);
    }
    return await res.json();
  } catch (err) {
    clearTimeout(id);
    throw err;
  }
}

export const financialApi = {
  getOverview: (params = {}) => {
    const q = new URLSearchParams();
    if (params.dateFrom || params.date_from) q.append('date_from', params.dateFrom || params.date_from);
    if (params.dateTo || params.date_to) q.append('date_to', params.dateTo || params.date_to);
    return request(`/api/finance/overview${q.toString() ? `?${q.toString()}` : ''}`);
  },

  getBills: (params = {}) => {
    const q = new URLSearchParams();
    if (params.page) q.append('page', params.page);
    if (params.pageSize || params.page_size) q.append('page_size', params.pageSize || params.page_size);
    if (params.status) q.append('status', params.status);
    if (params.search) q.append('search', params.search);
    if (params.dateFrom || params.date_from) q.append('date_from', params.dateFrom || params.date_from);
    if (params.dateTo || params.date_to) q.append('date_to', params.dateTo || params.date_to);
    if (params.sortBy || params.sort_by) q.append('sort_by', params.sortBy || params.sort_by);
    if (params.order) q.append('order', params.order);
    return request(`/api/finance/bills?${q.toString()}`);
  },

  getBillDetail: (billId) => request(`/api/finance/bills/${billId}`),
  getBillByAdmission: (admissionId) => request(`/api/finance/bills/admission/${admissionId}`),
  getBillByPatient: (patientId) => request(`/api/finance/bills/patient/${patientId}`),

  getInsuranceClaims: (params = {}) => {
    const q = new URLSearchParams();
    if (params.page) q.append('page', params.page);
    if (params.pageSize || params.page_size) q.append('page_size', params.pageSize || params.page_size);
    if (params.status) q.append('status', params.status);
    if (params.provider) q.append('provider', params.provider);
    if (params.search) q.append('search', params.search);
    if (params.dateFrom || params.date_from) q.append('date_from', params.dateFrom || params.date_from);
    if (params.dateTo || params.date_to) q.append('date_to', params.dateTo || params.date_to);
    return request(`/api/finance/insurance-claims?${q.toString()}`);
  },

  getPreauthorisations: (params = {}) => {
    const q = new URLSearchParams();
    if (params.page) q.append('page', params.page);
    if (params.pageSize || params.page_size) q.append('page_size', params.pageSize || params.page_size);
    if (params.status) q.append('status', params.status);
    if (params.search) q.append('search', params.search);
    if (params.owner) q.append('owner', params.owner);
    return request(`/api/finance/preauth?${q.toString()}`);
  },

  submitPreauth: (claimId) => request(`/api/finance/preauth/${claimId}/submit`, {
    method: 'POST'
  }),

  approvePreauth: (claimId, payload = {}) => request(`/api/finance/preauth/${claimId}/approve`, {
    method: 'POST',
    body: JSON.stringify(payload)
  }),

  rejectPreauth: (claimId, payload = {}) => request(`/api/finance/preauth/${claimId}/reject`, {
    method: 'POST',
    body: JSON.stringify(payload)
  }),

  updatePreauthStatus: (claimId, payload = {}) => request(`/api/finance/preauth/${claimId}/status`, {
    method: 'POST',
    body: JSON.stringify(payload)
  }),

  settleClaimCashless: (claimId) => request(`/api/finance/claims/${claimId}/settle`, {
    method: 'POST'
  }),

  appealClaim: (claimId, payload = {}) => request(`/api/finance/claims/${claimId}/appeal`, {
    method: 'POST',
    body: JSON.stringify(payload)
  }),

  resolveBillAdjustment: (billId, payload = {}) => request(`/api/finance/bills/${billId}/resolve`, {
    method: 'POST',
    body: JSON.stringify(payload)
  }),

  updateTaxSlab: (payload = {}) => request('/api/finance/tax-config/slabs', {
    method: 'POST',
    body: JSON.stringify(payload)
  }),

  getClaimsAnalytics: () => request('/api/finance/claims-analytics'),

  getFinanceDashboard: (params = {}) => {
    const q = new URLSearchParams();
    if (params.page) q.append('page', params.page);
    if (params.pageSize || params.page_size) q.append('page_size', params.pageSize || params.page_size);
    if (params.status && params.status !== "All") q.append('status', params.status);
    if (params.search && params.search.trim()) q.append('search', params.search.trim());
    if (params.dateFrom || params.date_from) q.append('date_from', params.dateFrom || params.date_from);
    if (params.dateTo || params.date_to) q.append('date_to', params.dateTo || params.date_to);
    return request(`/api/finance/dashboard${q.toString() ? '?' + q.toString() : ''}`);
  },

  getTaxConfig: () => request('/api/finance/tax-config'),

  issueGatePass: (billId) => request(`/api/finance/bills/${billId}/gate-pass`, {
    method: 'POST'
  }),

  recordPayment: (payload) => request('/api/finance/payments', {
    method: 'POST',
    body: JSON.stringify(payload)
  }),

  clearBill: (payload) => request('/api/finance/clear-bill', {
    method: 'POST',
    body: JSON.stringify(payload)
  }),

  clearBillById: (billId, paymentMethod = 'UPI', amount = null) => {
    const q = new URLSearchParams({ payment_method: paymentMethod });
    if (amount) q.append('amount', amount);
    return request(`/api/finance/bills/${billId}/clear?${q.toString()}`, {
      method: 'POST'
    });
  },

  getPatientBillingStatement: (patientId) => request(`/api/finance/patients/${patientId}/statement`),

  payOutstandingBalance: (payload) => request('/api/finance/pay-balance', {
    method: 'POST',
    body: JSON.stringify(payload)
  })
};
