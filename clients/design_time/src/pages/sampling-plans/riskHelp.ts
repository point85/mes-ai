export const riskHelp = {
  aql: "Acceptable quality level: the percentage of nonconforming units used as the producer-risk reference. Enter a percentage, for example 1.5 for 1.5%.",
  limiting_quality: "A poor-quality percentage of nonconforming units used as the consumer-risk reference. Where AQL is used, limiting quality must be greater than AQL. Enter a percentage, for example 10 for 10%.",
  alpha: "Producer's risk: the maximum probability of rejecting a lot at the AQL. Enter a percentage, for example 5 for 5%.",
  beta: "Consumer's risk: the maximum probability of accepting a lot at the limiting quality. Enter a percentage, for example 10 for 10%.",
  max_nonconforming: "The maximum estimated percentage of nonconforming units allowed for acceptance (M). The lot passes when the estimate is at or below this value. Enter a percentage, for example 3.04 for 3.04%.",
  one_sided_method: "Risk-based acceptance constant calculates the sample size and acceptance constant from the lot size, AQL, limiting quality, alpha, and beta. Manual sample size and M uses the entered sample size and maximum nonconforming percentage to evaluate the lot. With both limits selected, the manual two-sided method is used instead. These are custom calculations, not certified Z1.9 table lookups.",
} as const;
