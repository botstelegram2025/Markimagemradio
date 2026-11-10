import { extractApiList } from "../../lib/apiResponse";

export function normalizePublicPlans(payload) {
  return extractApiList(payload, ["plans", "items", "results", "rows"])
    .filter((plan) => plan && typeof plan === "object" && !Array.isArray(plan))
    .map((plan) => ({
      ...plan,
      features: Array.isArray(plan.features) ? plan.features : [],
    }));
}
