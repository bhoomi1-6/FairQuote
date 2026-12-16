# Revisit once the core flow works reliably

Not blocking. Come back to these after the intake -> DVLA -> pricing flow passes its tests end to end.

## Pricing inputs
- Decide whether `income` should be optional. Option: drop the factor and renormalise the other weights (income is 0.4 of 8.2), and label the quote "estimated". Needs a new branch and tests, so it is deferred. Currently required.
- Move `insurance_grade` to the vehicle only. It is currently in both `DriverInput` and the vehicle dict, so the two copies can disagree.
- Check what the DVLA mock returns. If `insurance_grade` is not in its response, decide where that value comes from.
- Reject unknown keys in the `weights` argument of `compute_rule_based_risk`. A typo currently adds a new weight and skews the score.
- Simplify `_income_factor`, `_usage_factor`, `_occupation_factor` and `_postcode_factor` now that inputs are validated (remove dead fallbacks and `or ""` guards, add `min_length=1` to occupation and postcode).
- Validate `premium_calculator.py` inputs the same way (it still uses `.get` with defaults).
- `Literal` fields are case-sensitive ("High" fails). Make sure the intake agent sends lowercase.

## Agent behaviour
- Add one line to the pricing agent prompt: if `risk_rule_engine` returns `invalid_input`, ask the user only for the listed fields and never fill in values.
- Intake layer should check for missing fields before calling the tool (front door), with the tool error as the backstop.
- If the DVLA lookup fails or finds nothing, ask the user to re-check the registration. If it still fails, stop and do not price a guessed vehicle.

## Quote integrity
- ~~Policy-type multipliers applied by the LLM~~ done: `compute_premium` applies TPO/TPFT/COMP in code and rejects unknown types.