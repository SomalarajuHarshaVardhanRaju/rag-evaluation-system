// Module 24: Azure Monitor, Application Insights, Action Group & Alerts (Bicep)
// Connects Application Insights to the existing Log Analytics Workspace and
// configures parameterized alerts without any hardcoded email addresses or secrets.

targetScope = 'resourceGroup'

@description('Deployment environment name (dev, staging, prod).')
param environment string

@description('Azure region for monitoring resources.')
param location string

@description('Short project prefix for resource names.')
param appPrefix string = 'rageval'

@description('Resource ID of the existing Log Analytics Workspace.')
param logAnalyticsWorkspaceId string

@description('Resource ID of the existing Application Insights component.')
param appInsightsId string

@description('Resource ID of the rag-api Container App.')
param apiContainerAppId string

@description('Resource ID of the rag-ui Container App.')
param uiContainerAppId string

@description('Resource tags.')
param tags object = {}

@description('List of email addresses for alert notifications (NO hardcoded defaults).')
param alertEmailReceivers array = []

@description('Optional webhook URI for alert notifications (Slack/Teams/PagerDuty proxy).')
param alertWebhookUrl string = ''

@description('Enable or disable scheduled/metric alert rules.')
param enableAlerts bool = true

@description('HTTP 5xx error rate threshold percentage.')
param alert5xxThresholdPercent int = 5

@description('High API P95 latency threshold in milliseconds.')
param alertLatencyP95Ms int = 3000

@description('Container restart count threshold over 15 minutes.')
param alertRestartThreshold int = 2

@description('CPU utilization threshold percentage for Container Apps.')
param alertCpuThresholdPercent int = 80

@description('Memory utilization threshold percentage for Container Apps.')
param alertMemoryThresholdPercent int = 80

@description('Gemini dependency / llm_generation failure count threshold over 5 minutes.')
param alertGeminiFailureThreshold int = 3

var actionGroupName = '${appPrefix}-${environment}-ag'
var emailReceivers = [
  for (email, i) in alertEmailReceivers: {
    name: 'email-receiver-${i}'
    emailAddress: email
    useCommonAlertSchema: true
  }
]
var webhookReceivers = empty(alertWebhookUrl)
  ? []
  : [
      {
        name: 'webhook-receiver-0'
        serviceUri: alertWebhookUrl
        useCommonAlertSchema: true
      }
    ]

// --------------------------------------------------
// 1. ACTION GROUP (CONFIGURABLE DESTINATIONS ONLY)
// --------------------------------------------------
resource actionGroup 'Microsoft.Insights/actionGroups@2023-01-01' = {
  name: actionGroupName
  location: 'Global'
  tags: tags
  properties: {
    groupShortName: take('${appPrefix}${environment}', 12)
    enabled: true
    emailReceivers: emailReceivers
    webhookReceivers: webhookReceivers
  }
}

// --------------------------------------------------
// 3. ALERT 1: HTTP 5xx ERROR RATE
// --------------------------------------------------
resource alert5xxRate 'Microsoft.Insights/scheduledQueryRules@2023-03-15-preview' = if (enableAlerts) {
  name: '${appPrefix}-${environment}-alert-5xx-rate'
  location: location
  tags: tags
  properties: {
    description: 'Triggers when HTTP 5xx error rate exceeds configured percentage over 5 minutes.'
    severity: 1
    enabled: true
    evaluationFrequency: 'PT5M'
    windowSize: 'PT5M'
    scopes: [
      appInsightsId
    ]
    criteria: {
      allOf: [
        {
          query: 'AppRequests | summarize total = count(), errors = countif(toint(ResultCode) >= 500) | extend errorRate = iff(total > 0, todouble(errors) * 100.0 / total, 0.0) | where errorRate > ${alert5xxThresholdPercent}'
          timeAggregation: 'Count'
          operator: 'GreaterThan'
          threshold: 0
          failingPeriods: {
            numberOfEvaluationPeriods: 1
            minFailingPeriodsToAlert: 1
          }
        }
      ]
    }
    actions: {
      actionGroups: [
        actionGroup.id
      ]
    }
  }
}

// --------------------------------------------------
// 4. ALERT 2: HIGH API LATENCY (P95)
// --------------------------------------------------
resource alertHighLatency 'Microsoft.Insights/scheduledQueryRules@2023-03-15-preview' = if (enableAlerts) {
  name: '${appPrefix}-${environment}-alert-high-latency-p95'
  location: location
  tags: tags
  properties: {
    description: 'Triggers when API P95 latency exceeds configured millisecond threshold over 5 minutes.'
    severity: 2
    enabled: true
    evaluationFrequency: 'PT5M'
    windowSize: 'PT5M'
    scopes: [
      appInsightsId
    ]
    criteria: {
      allOf: [
        {
          query: 'AppRequests | where Name has "/api/v1/" | summarize p95 = percentile(DurationMs, 95) | where p95 > ${alertLatencyP95Ms}'
          timeAggregation: 'Count'
          operator: 'GreaterThan'
          threshold: 0
          failingPeriods: {
            numberOfEvaluationPeriods: 2
            minFailingPeriodsToAlert: 2
          }
        }
      ]
    }
    actions: {
      actionGroups: [
        actionGroup.id
      ]
    }
  }
}

// --------------------------------------------------
// 5. ALERT 3: CONTAINER RESTARTS (rag-api)
// --------------------------------------------------
resource alertApiRestarts 'Microsoft.Insights/metricAlerts@2018-03-01' = if (enableAlerts) {
  name: '${appPrefix}-${environment}-alert-api-restarts'
  location: 'Global'
  tags: tags
  properties: {
    description: 'Triggers when rag-api restarts exceed threshold over 15 minutes.'
    severity: 1
    enabled: true
    scopes: [
      apiContainerAppId
    ]
    evaluationFrequency: 'PT5M'
    windowSize: 'PT15M'
    criteria: {
      'odata.type': 'Microsoft.Azure.Monitor.SingleResourceMultipleMetricCriteria'
      allOf: [
        {
          criterionType: 'StaticThresholdCriterion'
          name: 'RestartCountHigh'
          metricName: 'RestartCount'
          operator: 'GreaterThan'
          threshold: alertRestartThreshold
          timeAggregation: 'Total'
        }
      ]
    }
    actions: [
      {
        actionGroupId: actionGroup.id
      }
    ]
  }
}

// --------------------------------------------------
// 6. ALERT 4: API AVAILABILITY FAILURES (/health & /ready)
// --------------------------------------------------
resource alertAvailability 'Microsoft.Insights/scheduledQueryRules@2023-03-15-preview' = if (enableAlerts) {
  name: '${appPrefix}-${environment}-alert-api-availability'
  location: location
  tags: tags
  properties: {
    description: 'Triggers when API readiness/health probes fail or stop reporting.'
    severity: 0
    enabled: true
    evaluationFrequency: 'PT5M'
    windowSize: 'PT5M'
    scopes: [
      appInsightsId
    ]
    criteria: {
      allOf: [
        {
          query: 'AppRequests | where Name has "/health" or Name has "/ready" | summarize total = count(), failed = countif(Success == false) | where failed > 0 or total == 0'
          timeAggregation: 'Count'
          operator: 'GreaterThan'
          threshold: 0
          failingPeriods: {
            numberOfEvaluationPeriods: 1
            minFailingPeriodsToAlert: 1
          }
        }
      ]
    }
    actions: {
      actionGroups: [
        actionGroup.id
      ]
    }
  }
}

// --------------------------------------------------
// 7. ALERT 5: CPU & MEMORY UTILIZATION (rag-api & rag-ui)
// --------------------------------------------------
resource alertApiCpu 'Microsoft.Insights/metricAlerts@2018-03-01' = if (enableAlerts) {
  name: '${appPrefix}-${environment}-alert-api-cpu'
  location: 'Global'
  tags: tags
  properties: {
    description: 'Triggers when rag-api CPU utilization exceeds threshold.'
    severity: 2
    enabled: true
    scopes: [
      apiContainerAppId
    ]
    evaluationFrequency: 'PT5M'
    windowSize: 'PT10M'
    criteria: {
      'odata.type': 'Microsoft.Azure.Monitor.SingleResourceMultipleMetricCriteria'
      allOf: [
        {
          criterionType: 'StaticThresholdCriterion'
          name: 'ApiCpuHigh'
          metricName: 'UsageNanoCores'
          operator: 'GreaterThan'
          threshold: alertCpuThresholdPercent * 5000000
          timeAggregation: 'Average'
        }
      ]
    }
    actions: [
      {
        actionGroupId: actionGroup.id
      }
    ]
  }
}

resource alertApiMemory 'Microsoft.Insights/metricAlerts@2018-03-01' = if (enableAlerts) {
  name: '${appPrefix}-${environment}-alert-api-memory'
  location: 'Global'
  tags: tags
  properties: {
    description: 'Triggers when rag-api working set memory exceeds threshold (relative to 1Gi default).'
    severity: 2
    enabled: true
    scopes: [
      apiContainerAppId
    ]
    evaluationFrequency: 'PT5M'
    windowSize: 'PT10M'
    criteria: {
      'odata.type': 'Microsoft.Azure.Monitor.SingleResourceMultipleMetricCriteria'
      allOf: [
        {
          criterionType: 'StaticThresholdCriterion'
          name: 'ApiMemoryHigh'
          metricName: 'WorkingSetBytes'
          operator: 'GreaterThan'
          threshold: alertMemoryThresholdPercent * 10737418
          timeAggregation: 'Average'
        }
      ]
    }
    actions: [
      {
        actionGroupId: actionGroup.id
      }
    ]
  }
}

resource alertUiCpu 'Microsoft.Insights/metricAlerts@2018-03-01' = if (enableAlerts) {
  name: '${appPrefix}-${environment}-alert-ui-cpu'
  location: 'Global'
  tags: tags
  properties: {
    description: 'Triggers when rag-ui CPU utilization exceeds threshold.'
    severity: 2
    enabled: true
    scopes: [
      uiContainerAppId
    ]
    evaluationFrequency: 'PT5M'
    windowSize: 'PT10M'
    criteria: {
      'odata.type': 'Microsoft.Azure.Monitor.SingleResourceMultipleMetricCriteria'
      allOf: [
        {
          criterionType: 'StaticThresholdCriterion'
          name: 'UiCpuHigh'
          metricName: 'UsageNanoCores'
          operator: 'GreaterThan'
          threshold: alertCpuThresholdPercent * 5000000
          timeAggregation: 'Average'
        }
      ]
    }
    actions: [
      {
        actionGroupId: actionGroup.id
      }
    ]
  }
}

// --------------------------------------------------
// 8. ALERT 6: GEMINI DEPENDENCY FAILURES
// --------------------------------------------------
resource alertGeminiFailures 'Microsoft.Insights/scheduledQueryRules@2023-03-15-preview' = if (enableAlerts) {
  name: '${appPrefix}-${environment}-alert-gemini-failures'
  location: location
  tags: tags
  properties: {
    description: 'Triggers when Gemini llm_generation spans or outbound dependencies fail repeatedly.'
    severity: 1
    enabled: true
    evaluationFrequency: 'PT5M'
    windowSize: 'PT5M'
    scopes: [
      appInsightsId
    ]
    criteria: {
      allOf: [
        {
          query: 'AppDependencies | where (Name has "llm_generation" or Target has "generativelanguage") and Success == false | summarize failures = count() | where failures >= ${alertGeminiFailureThreshold}'
          timeAggregation: 'Count'
          operator: 'GreaterThan'
          threshold: 0
          failingPeriods: {
            numberOfEvaluationPeriods: 1
            minFailingPeriodsToAlert: 1
          }
        }
      ]
    }
    actions: {
      actionGroups: [
        actionGroup.id
      ]
    }
  }
}

output actionGroupName string = actionGroup.name
output logAnalyticsWorkspaceId string = logAnalyticsWorkspaceId
