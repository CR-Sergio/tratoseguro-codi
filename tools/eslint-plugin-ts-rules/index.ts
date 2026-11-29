import { noNumberMoney } from "./rules/no-number-money.ts";

export default {
  meta: { name: "ts-rules" },
  rules: { "no-number-money": noNumberMoney },
};
