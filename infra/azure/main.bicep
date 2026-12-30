// Module 23: Azure Container Apps Infrastructure as Code (Bicep)
// Provisions:
//   - Log Analytics Workspace (30-day retention, PerGB2018)
//   - User-Assigned Managed Identity (AcrPull + Key Vault Secrets User RBAC)
//   - Azure Container Registry (Basic SKU default, admin user disabled)
//   - Azure Key Vault (RBAC enabled, soft-delete enabled; NO secret values in Bicep)
//   - Storage Account (Standard_LRS) + Azure Files shares for ChromaDB & Observability
//   - Azure Container Apps Environment with persistent Azure Files mounts
//   - Container App: rag-api (INTERNAL ingress only, health/readiness/startup probes)
//   - Container App: rag-ui  (EXTERNAL HTTPS ingress, connects via internal API FQDN)
//
// NOTE: Populate Key Vault secrets ('google-api-key' and 'rag-api-key') out-of-band
// via `az keyvault secret set` before first deployment. Never hardcode secrets here.

targetScope = 'resourceGroup'

@description('Deployment environment name (e.g., dev, staging, prod).')
@allowed([
  'dev'
  'staging'
  'prod'
])
param environment string = 'prod'

@description('Azure region for all provisioned resources.')
param location string = resourceGroup().location

@description('Short project prefix used to construct resource names.')
@minLength(3)
@maxLength(16)
param appPrefix string = 'rageval'

@description('Immutable Docker image tag based on Git commit SHA. Do NOT use latest.')
@minLength(7)
param imageTag string

@description('Name of the existing Key Vault secret holding GOOGLE_API_KEY.')
param googleApiKeySecretName string = 'google-api-key'

@description('Name of the existing Key Vault secret holding RAG_API_KEY.')
param ragApiKeySecretName string = 'rag-api-key'

@description('Gemini LLM model name (non-secret configuration).')
param geminiModel string = 'gemini-3.5-flash-lite'

@description('Gemini embedding model name (non-secret configuration).')
param geminiEmbeddingModel string = 'gemini-embedding-001'

@description('ACR SKU (Basic is cost-aware for single-project deployments).')
@allowed([
  'Basic'
  'Standard'
  'Premium'
])
param acrSku string = 'Basic'

@description('Storage share quota in GiB for ChromaDB persistent storage.')
@minValue(1)
@maxValue(100)
param chromaShareQuotaGiB int = 5

@description('Storage share quota in GiB for SQLite observability storage.')
@minValue(1)
@maxValue(100)
param observabilityShareQuotaGiB int = 5

@description('CPU allocation for rag-api container.')
param apiCpu string = '0.5'

@description('Memory allocation for rag-api container.')
param apiMemory string = '1Gi'

@description('Minimum replicas for rag-api. Keep at 1 while using SQLite on Azure Files.')
@minValue(1)
@maxValue(10)
param apiMinReplicas int = 1

@description('Maximum replicas for rag-api. Keep at 1 while using SQLite on Azure Files to prevent concurrent multi-writer locking/corruption over SMB.')
@minValue(1)
@maxValue(10)
param apiMaxReplicas int = 1

@description('CPU allocation for rag-ui container.')
param uiCpu string = '0.5'

@description('Memory allocation for rag-ui container.')
param uiMemory string = '1Gi'

@description('Minimum replicas for rag-ui (0 allows scale-to-zero in dev to save cost).')
@minValue(0)
@maxValue(10)
param uiMinReplicas int = 1

@description('Maximum replicas for rag-ui.')
@minValue(1)
@maxValue(10)
param uiMaxReplicas int = 3

@description('CPU allocation for rag-frontend (React + Nginx) container.')
param frontendCpu string = '0.25'

@description('Memory allocation for rag-frontend container.')
param frontendMemory string = '0.5Gi'

@description('Minimum replicas for rag-frontend (0 allows scale-to-zero in dev to save cost).')
@minValue(0)
@maxValue(10)
param frontendMinReplicas int = 1

@description('Maximum replicas for rag-frontend.')
@minValue(1)
@maxValue(10)
param frontendMaxReplicas int = 2

@description('Comma-separated approved frontend origins for FastAPI CORS (empty uses same-origin Nginx proxy).')
param corsAllowOrigins string = ''

@description('Application Insights retention in days (cost control).')
@minValue(30)
@maxValue(730)
param appInsightsRetentionInDays int = 30

@description('Application Insights sampling percentage (1-100; lower reduces cost).')
@minValue(1)
@maxValue(100)
param appInsightsSamplingPercentage int = 100

@description('Enable Azure Monitor alert rules (Module 24).')
param enableAlerts bool = true

@description('Alert notification email addresses (NO hardcoded defaults).')
param alertEmailReceivers array = []

@description('Optional webhook URI for alert notifications.')
param alertWebhookUrl string = ''

var uniqueSuffix = toLower(uniqueString(resourceGroup().id, appPrefix, environment))
var baseName = '${appPrefix}-${environment}'

// Globally unique names (strict alphanumeric for ACR & Storage)
var acrName = toLower('${appPrefix}${environment}${take(uniqueSuffix, 8)}acr')
var storageName = toLower('${appPrefix}${environment}${take(uniqueSuffix, 8)}st')
var keyVaultName = toLower('${appPrefix}-${environment}-${take(uniqueSuffix, 6)}-kv')
var logAnalyticsName = '${baseName}-law'
var appInsightsName = '${baseName}-appi'
var managedIdentityName = '${baseName}-id'
var containerEnvName = '${baseName}-cae'
var apiAppName = 'rag-api'
var uiAppName = 'rag-ui'
var frontendAppName = 'rag-frontend'

var chromaShareName = 'chroma-data'
var obsShareName = 'observability-data'

var tags = {
  project: 'rag-evaluation-system'
  environment: environment
  managedBy: 'bicep'
  module: '23'
}

// Built-in Azure RBAC Role Definition IDs
var acrPullRoleId = subscriptionResourceId('Microsoft.Authorization/roleDefinitions', '7f951dda-4ed3-4680-a7ca-43fe172d538d')
var keyVaultSecretsUserRoleId = subscriptionResourceId('Microsoft.Authorization/roleDefinitions', '4633458b-17de-408a-b874-0445c86b69e6')

// --------------------------------------------------
// 1. LOG ANALYTICS WORKSPACE
// --------------------------------------------------
resource logAnalytics 'Microsoft.OperationalInsights/workspaces@2022-10-01' = {
  name: logAnalyticsName
  location: location
  tags: tags
  properties: {
    sku: {
      name: 'PerGB2018'
    }
    retentionInDays: 30
  }
}

// --------------------------------------------------
// 1b. APPLICATION INSIGHTS (MODULE 24, WORKSPACE-BASED)
// --------------------------------------------------
resource appInsights 'Microsoft.Insights/components@2020-02-02' = {
  name: appInsightsName
  location: location
  tags: tags
  kind: 'web'
  properties: {
    Application_Type: 'web'
    WorkspaceResourceId: logAnalytics.id
    RetentionInDays: appInsightsRetentionInDays
    SamplingPercentage: appInsightsSamplingPercentage
    IngestionMode: 'LogAnalytics'
    DisableLocalAuth: false
    DisableIpMasking: false
  }
}

// --------------------------------------------------
// 2. USER-ASSIGNED MANAGED IDENTITY
// --------------------------------------------------
resource appIdentity 'Microsoft.ManagedIdentity/userAssignedIdentities@2023-01-31' = {
  name: managedIdentityName
  location: location
  tags: tags
}

// --------------------------------------------------
// 3. AZURE CONTAINER REGISTRY (NO ADMIN USER)
// --------------------------------------------------
resource acr 'Microsoft.ContainerRegistry/registries@2023-07-01' = {
  name: acrName
  location: location
  tags: tags
  sku: {
    name: acrSku
  }
  properties: {
    adminUserEnabled: false
    publicNetworkAccess: 'Enabled'
  }
}

resource acrPullAssignment 'Microsoft.Authorization/roleAssignments@2022-04-01' = {
  name: guid(acr.id, appIdentity.id, acrPullRoleId)
  scope: acr
  properties: {
    principalId: appIdentity.properties.principalId
    principalType: 'ServicePrincipal'
    roleDefinitionId: acrPullRoleId
  }
}

// --------------------------------------------------
// 4. AZURE KEY VAULT (RBAC MODE, NO HARDCODED SECRETS)
// --------------------------------------------------
resource keyVault 'Microsoft.KeyVault/vaults@2023-07-01' = {
  name: keyVaultName
  location: location
  tags: tags
  properties: {
    tenantId: subscription().tenantId
    sku: {
      family: 'A'
      name: 'standard'
    }
    enableRbacAuthorization: true
    enableSoftDelete: true
    softDeleteRetentionInDays: 7
    publicNetworkAccess: 'Enabled'
  }
}

resource kvSecretsUserAssignment 'Microsoft.Authorization/roleAssignments@2022-04-01' = {
  name: guid(keyVault.id, appIdentity.id, keyVaultSecretsUserRoleId)
  scope: keyVault
  properties: {
    principalId: appIdentity.properties.principalId
    principalType: 'ServicePrincipal'
    roleDefinitionId: keyVaultSecretsUserRoleId
  }
}

// --------------------------------------------------
// 5. PERSISTENT STORAGE (AZURE FILES FOR CHROMADB & SQLITE)
// --------------------------------------------------
resource storage 'Microsoft.Storage/storageAccounts@2023-01-01' = {
  name: storageName
  location: location
  tags: tags
  sku: {
    name: 'Standard_LRS'
  }
  kind: 'StorageV2'
  properties: {
    accessTier: 'Hot'
    minimumTlsVersion: 'TLS1_2'
    supportsHttpsTrafficOnly: true
    allowBlobPublicAccess: false
  }
}

resource fileService 'Microsoft.Storage/storageAccounts/fileServices@2023-01-01' = {
  parent: storage
  name: 'default'
}

resource chromaShare 'Microsoft.Storage/storageAccounts/fileServices/shares@2023-01-01' = {
  parent: fileService
  name: chromaShareName
  properties: {
    shareQuota: chromaShareQuotaGiB
    enabledProtocols: 'SMB'
  }
}

resource obsShare 'Microsoft.Storage/storageAccounts/fileServices/shares@2023-01-01' = {
  parent: fileService
  name: obsShareName
  properties: {
    shareQuota: observabilityShareQuotaGiB
    enabledProtocols: 'SMB'
  }
}

// --------------------------------------------------
// 6. CONTAINER APPS ENVIRONMENT & STORAGE LINKS
// --------------------------------------------------
resource containerEnv 'Microsoft.App/managedEnvironments@2024-03-01' = {
  name: containerEnvName
  location: location
  tags: tags
  properties: {
    appLogsConfiguration: {
      destination: 'log-analytics'
      logAnalyticsConfiguration: {
        customerId: logAnalytics.properties.customerId
        sharedKey: logAnalytics.listKeys().primarySharedKey
      }
    }
  }
}

resource chromaEnvStorage 'Microsoft.App/managedEnvironments/storages@2024-03-01' = {
  parent: containerEnv
  name: 'chromastorage'
  properties: {
    azureFile: {
      accountName: storage.name
      accountKey: storage.listKeys().keys[0].value
      shareName: chromaShareName
      accessMode: 'ReadWrite'
    }
  }
  dependsOn: [
    chromaShare
  ]
}

resource obsEnvStorage 'Microsoft.App/managedEnvironments/storages@2024-03-01' = {
  parent: containerEnv
  name: 'obsstorage'
  properties: {
    azureFile: {
      accountName: storage.name
      accountKey: storage.listKeys().keys[0].value
      shareName: obsShareName
      accessMode: 'ReadWrite'
    }
  }
  dependsOn: [
    obsShare
  ]
}

// --------------------------------------------------
// 7. CONTAINER APP: rag-api (INTERNAL INGRESS ONLY)
// --------------------------------------------------
resource ragApi 'Microsoft.App/containerApps@2024-03-01' = {
  name: apiAppName
  location: location
  tags: tags
  identity: {
    type: 'UserAssigned'
    userAssignedIdentities: {
      '${appIdentity.id}': {}
    }
  }
  properties: {
    managedEnvironmentId: containerEnv.id
    configuration: {
      activeRevisionsMode: 'Single'
      ingress: {
        external: false
        targetPort: 8000
        transport: 'auto'
        allowInsecure: false
      }
      registries: [
        {
          server: acr.properties.loginServer
          identity: appIdentity.id
        }
      ]
      secrets: [
        {
          name: 'google-api-key'
          keyVaultUrl: '${keyVault.properties.vaultUri}secrets/${googleApiKeySecretName}'
          identity: appIdentity.id
        }
        {
          name: 'rag-api-key'
          keyVaultUrl: '${keyVault.properties.vaultUri}secrets/${ragApiKeySecretName}'
          identity: appIdentity.id
        }
      ]
    }
    template: {
      terminationGracePeriodSeconds: 30
      containers: [
        {
          name: 'rag-api'
          image: '${acr.properties.loginServer}/rag-evaluation-api:${imageTag}'
          resources: {
            cpu: json(apiCpu)
            memory: apiMemory
          }
          env: [
            {
              name: 'GOOGLE_API_KEY'
              secretRef: 'google-api-key'
            }
            {
              name: 'RAG_API_KEY'
              secretRef: 'rag-api-key'
            }
            {
              name: 'GEMINI_MODEL'
              value: geminiModel
            }
            {
              name: 'GEMINI_EMBEDDING_MODEL'
              value: geminiEmbeddingModel
            }
            {
              name: 'OBSERVABILITY_ENABLED'
              value: 'true'
            }
            {
              name: 'OBSERVABILITY_DB_PATH'
              value: '/app/data/observability/observability.db'
            }
            {
              name: 'PRICING_CONFIG_PATH'
              value: '/app/config/pricing.json'
            }
            {
              name: 'OTEL_ENABLED'
              value: 'true'
            }
            {
              name: 'AZURE_MONITOR_ENABLED'
              value: 'true'
            }
            {
              name: 'APPLICATIONINSIGHTS_CONNECTION_STRING'
              value: appInsights.properties.ConnectionString
            }
            {
              name: 'OTEL_SERVICE_NAME'
              value: 'rag-evaluation-api'
            }
            {
              name: 'PROMETHEUS_ENABLED'
              value: 'true'
            }
            {
              name: 'RATE_LIMIT_REQUESTS'
              value: '60'
            }
            {
              name: 'RATE_LIMIT_WINDOW_SECONDS'
              value: '60'
            }
            {
              name: 'GEMINI_TIMEOUT_SECONDS'
              value: '30'
            }
            {
              name: 'GEMINI_MAX_RETRIES'
              value: '3'
            }
            {
              name: 'GEMINI_CIRCUIT_FAILURE_THRESHOLD'
              value: '5'
            }
            {
              name: 'GEMINI_CIRCUIT_RECOVERY_SECONDS'
              value: '30'
            }
            {
              name: 'CORS_ALLOW_ORIGINS'
              value: corsAllowOrigins
            }
          ]
          volumeMounts: [
            {
              volumeName: 'chroma-volume'
              mountPath: '/app/data/chroma_db'
            }
            {
              volumeName: 'obs-volume'
              mountPath: '/app/data/observability'
            }
          ]
          probes: [
            {
              type: 'Startup'
              httpGet: {
                path: '/health'
                port: 8000
              }
              initialDelaySeconds: 5
              periodSeconds: 5
              failureThreshold: 12
            }
            {
              type: 'Liveness'
              httpGet: {
                path: '/health'
                port: 8000
              }
              initialDelaySeconds: 15
              periodSeconds: 30
              failureThreshold: 3
            }
            {
              type: 'Readiness'
              httpGet: {
                path: '/ready'
                port: 8000
              }
              initialDelaySeconds: 10
              periodSeconds: 15
              failureThreshold: 3
            }
          ]
        }
      ]
      volumes: [
        {
          name: 'chroma-volume'
          storageName: 'chromastorage'
          storageType: 'AzureFile'
        }
        {
          name: 'obs-volume'
          storageName: 'obsstorage'
          storageType: 'AzureFile'
        }
      ]
      scale: {
        minReplicas: apiMinReplicas
        maxReplicas: apiMaxReplicas
        rules: [
          {
            name: 'http-scaling'
            http: {
              metadata: {
                concurrentRequests: '20'
              }
            }
          }
        ]
      }
    }
  }
  dependsOn: [
    acrPullAssignment
    kvSecretsUserAssignment
    chromaEnvStorage
    obsEnvStorage
  ]
}

// --------------------------------------------------
// 8. CONTAINER APP: rag-ui (EXTERNAL HTTPS INGRESS)
// --------------------------------------------------
resource ragUi 'Microsoft.App/containerApps@2024-03-01' = {
  name: uiAppName
  location: location
  tags: tags
  identity: {
    type: 'UserAssigned'
    userAssignedIdentities: {
      '${appIdentity.id}': {}
    }
  }
  properties: {
    managedEnvironmentId: containerEnv.id
    configuration: {
      activeRevisionsMode: 'Single'
      ingress: {
        external: true
        targetPort: 8501
        transport: 'auto'
        allowInsecure: false
      }
      registries: [
        {
          server: acr.properties.loginServer
          identity: appIdentity.id
        }
      ]
      secrets: [
        {
          name: 'google-api-key'
          keyVaultUrl: '${keyVault.properties.vaultUri}secrets/${googleApiKeySecretName}'
          identity: appIdentity.id
        }
        {
          name: 'rag-api-key'
          keyVaultUrl: '${keyVault.properties.vaultUri}secrets/${ragApiKeySecretName}'
          identity: appIdentity.id
        }
      ]
    }
    template: {
      terminationGracePeriodSeconds: 30
      containers: [
        {
          name: 'rag-ui'
          image: '${acr.properties.loginServer}/rag-evaluation-ui:${imageTag}'
          resources: {
            cpu: json(uiCpu)
            memory: uiMemory
          }
          env: [
            {
              name: 'GOOGLE_API_KEY'
              secretRef: 'google-api-key'
            }
            {
              name: 'RAG_API_KEY'
              secretRef: 'rag-api-key'
            }
            {
              name: 'RAG_API_BASE_URL'
              value: 'https://${ragApi.properties.configuration.ingress.fqdn}'
            }
            {
              name: 'GEMINI_MODEL'
              value: geminiModel
            }
            {
              name: 'GEMINI_EMBEDDING_MODEL'
              value: geminiEmbeddingModel
            }
            {
              name: 'OBSERVABILITY_DB_PATH'
              value: '/app/data/observability/observability.db'
            }
            {
              name: 'PRICING_CONFIG_PATH'
              value: '/app/config/pricing.json'
            }
          ]
          volumeMounts: [
            {
              volumeName: 'chroma-volume'
              mountPath: '/app/data/chroma_db'
            }
            {
              volumeName: 'obs-volume'
              mountPath: '/app/data/observability'
            }
          ]
          probes: [
            {
              type: 'Startup'
              httpGet: {
                path: '/_stcore/health'
                port: 8501
              }
              initialDelaySeconds: 5
              periodSeconds: 5
              failureThreshold: 12
            }
            {
              type: 'Liveness'
              httpGet: {
                path: '/_stcore/health'
                port: 8501
              }
              initialDelaySeconds: 15
              periodSeconds: 30
              failureThreshold: 3
            }
            {
              type: 'Readiness'
              httpGet: {
                path: '/_stcore/health'
                port: 8501
              }
              initialDelaySeconds: 10
              periodSeconds: 15
              failureThreshold: 3
            }
          ]
        }
      ]
      volumes: [
        {
          name: 'chroma-volume'
          storageName: 'chromastorage'
          storageType: 'AzureFile'
        }
        {
          name: 'obs-volume'
          storageName: 'obsstorage'
          storageType: 'AzureFile'
        }
      ]
      scale: {
        minReplicas: uiMinReplicas
        maxReplicas: uiMaxReplicas
        rules: [
          {
            name: 'http-scaling'
            http: {
              metadata: {
                concurrentRequests: '25'
              }
            }
          }
        ]
      }
    }
  }
  dependsOn: [
    acrPullAssignment
    kvSecretsUserAssignment
    chromaEnvStorage
    obsEnvStorage
    ragApi
  ]
}

// --------------------------------------------------
// 8b. CONTAINER APP: rag-frontend (REACT + NGINX, EXTERNAL HTTPS)
// --------------------------------------------------
resource ragFrontend 'Microsoft.App/containerApps@2024-03-01' = {
  name: frontendAppName
  location: location
  tags: tags
  identity: {
    type: 'UserAssigned'
    userAssignedIdentities: {
      '${appIdentity.id}': {}
    }
  }
  properties: {
    managedEnvironmentId: containerEnv.id
    configuration: {
      activeRevisionsMode: 'Single'
      ingress: {
        external: true
        targetPort: 80
        transport: 'auto'
        allowInsecure: false
      }
      registries: [
        {
          server: acr.properties.loginServer
          identity: appIdentity.id
        }
      ]
    }
    template: {
      terminationGracePeriodSeconds: 15
      containers: [
        {
          name: 'rag-frontend'
          image: '${acr.properties.loginServer}/rag-evaluation-frontend:${imageTag}'
          resources: {
            cpu: json(frontendCpu)
            memory: frontendMemory
          }
          env: [
            {
              name: 'API_UPSTREAM_URL'
              value: 'https://${ragApi.properties.configuration.ingress.fqdn}'
            }
          ]
          probes: [
            {
              type: 'Startup'
              httpGet: {
                path: '/healthz'
                port: 80
              }
              initialDelaySeconds: 2
              periodSeconds: 5
              failureThreshold: 6
            }
            {
              type: 'Liveness'
              httpGet: {
                path: '/healthz'
                port: 80
              }
              initialDelaySeconds: 10
              periodSeconds: 30
              failureThreshold: 3
            }
            {
              type: 'Readiness'
              httpGet: {
                path: '/healthz'
                port: 80
              }
              initialDelaySeconds: 5
              periodSeconds: 15
              failureThreshold: 3
            }
          ]
        }
      ]
      scale: {
        minReplicas: frontendMinReplicas
        maxReplicas: frontendMaxReplicas
        rules: [
          {
            name: 'http-scaling'
            http: {
              metadata: {
                concurrentRequests: '50'
              }
            }
          }
        ]
      }
    }
  }
  dependsOn: [
    acrPullAssignment
    ragApi
  ]
}

// --------------------------------------------------
// 9. AZURE MONITOR ACTION GROUP & ALERTS (MODULE 24)
// --------------------------------------------------
module monitoring 'monitoring.bicep' = {
  name: '${baseName}-monitoring'
  params: {
    environment: environment
    location: location
    appPrefix: appPrefix
    logAnalyticsWorkspaceId: logAnalytics.id
    appInsightsId: appInsights.id
    apiContainerAppId: ragApi.id
    uiContainerAppId: ragUi.id
    tags: tags
    enableAlerts: enableAlerts
    alertEmailReceivers: alertEmailReceivers
    alertWebhookUrl: alertWebhookUrl
  }
}

// --------------------------------------------------
// OUTPUTS (NON-SECRET IDENTIFIERS ONLY)
// --------------------------------------------------
output acrLoginServer string = acr.properties.loginServer
output keyVaultName string = keyVault.name
output managedIdentityClientId string = appIdentity.properties.clientId
output apiInternalFqdn string = ragApi.properties.configuration.ingress.fqdn
output uiExternalUrl string = 'https://${ragUi.properties.configuration.ingress.fqdn}'
output frontendExternalUrl string = 'https://${ragFrontend.properties.configuration.ingress.fqdn}'
output storageAccountName string = storage.name
output appInsightsName string = appInsights.name
output actionGroupName string = monitoring.outputs.actionGroupName
