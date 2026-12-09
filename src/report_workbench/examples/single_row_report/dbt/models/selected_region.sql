select
    region,
    actual_sales,
    sales_target,
    actual_sales - sales_target as variance
from inputs.region_metrics
where region = 'North'
