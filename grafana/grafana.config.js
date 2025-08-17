const config = {
  // Grafana服务基础配置
  baseUrl: 'http://localhost:3000',  // 替换为您的Grafana地址
  defaultHeaders: {
    'Authorization': 'Bearer glsa_s2s05mFdiTCtas9xWMbMhlhXVAAcTKld_7db6d8a2',  // 替换为您的API密钥
    'Content-Type': 'application/json'
  },
  
  // 预定义查询配置
  queries: {
    cpu_usage: {
      curl: `curl 'curl 'http://localhost:3000/api/ds/query'\\
        -X POST \\
        -H 'Content-Type: application/json' \\
        -d '{"queries":[{"refId":"A","expr":"rate(cpu_usage[5m])","range":{"from":"now-1h","to":"now"}}]}'`,
      systemPrompt: `您是CPU性能分析专家。请从以下维度分析CPU使用率：
      1. 趋势变化与异常点识别；
      2. 性能瓶颈及根因分析；
      3. 优化建议与预警阈值；
      4. 对业务系统的潜在影响评估。`
    },
    flame_graph: {
      // Grafana SQL 数据源查询 API
      url: "api/ds/query?ds_type=mysql&requestId=Q120",
      method: "POST",
      data: {
        sql: `
WITH RECURSIVE flame_nodes AS (
  SELECT
      id,
      chain_names_root_to_node,
      0 AS level,
      SUBSTRING_INDEX(chain_names_root_to_node, '>', 1) AS label,
      chain_names_root_to_node AS remaining,
      1 AS self
  FROM full_trace_chain

  UNION ALL

  SELECT
      id,
      chain_names_root_to_node,
      level + 1 AS level,
      SUBSTRING_INDEX(SUBSTRING_INDEX(remaining, '>', 2), '>', -1) AS label,
      SUBSTR(remaining, LOCATE('>', remaining) + 1) AS remaining,
      1 AS self
  FROM flame_nodes
  WHERE remaining LIKE '%>%'
)
SELECT
    label,
    CAST(level AS SIGNED) AS level,
    COUNT(*) AS value,
    SUM(self) AS self
FROM flame_nodes
GROUP BY label, level
ORDER BY level, label;
        `
      },

      // AI 分析提示
      systemPrompt: `
您是火焰图性能分析专家，请对 MySQL 中生成的 flame_nodes 数据进行深入分析。
分析内容包括：
1. 找出热点函数或方法（调用次数最多的节点）
2. 异常或异常增长的节点
3. 各层级函数分布情况
4. 提供优化建议以改善性能和降低热点
请输出详细的中文分析报告。
`
    }
  },
  
  // 健康检查配置
  healthCheck: { 
    url: 'api/health',
    timeout: 5000
  }
};

export default config;
