select coalesce(sum(sales_amount), 0) as total_sales
from processed.regional_sales
