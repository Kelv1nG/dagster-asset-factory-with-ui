select
    targets.sales_region as region,
    targets.owner,
    targets.monthly_target as target_amount,
    coalesce(sales.sales_amount, 0) as actual_sales,
    coalesce(sales.sales_amount, 0) - targets.monthly_target as variance
from inputs.targets as targets
left join processed.regional_sales as sales on sales.region = targets.sales_region
order by targets.sales_region
