select
    region,
    sum(quantity * unit_price) as sales_amount
from inputs.sales
where transaction_date >= cast('{{ var("partition_start") }}' as date)
  and transaction_date < cast('{{ var("partition_end") }}' as date)
  and status = 'completed'
group by region
order by region
