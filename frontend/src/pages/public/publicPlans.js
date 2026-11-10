export function normalizePublicPlans(payload) {
  const rows = Array.isArray(payload)
    ? payload
    : Array.isArray(payload?.plans)
      ? payload.plans
      : Array.isArray(payload?.items)
        ? payload.items
        : Array.isArray(payload?.data)
          ? payload.data
          : [];

  return rows
    .filter((plan) => plan && typeof plan === "object" && !Array.isArray(plan))
    .map((plan) => ({
      ...plan,
      features: Array.isArray(plan.features) ? plan.features : [],
    }));
}
