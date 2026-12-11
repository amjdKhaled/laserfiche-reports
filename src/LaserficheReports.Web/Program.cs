using LaserficheReports.Application.Interfaces;
using LaserficheReports.Domain.Entities;
using LaserficheReports.Domain.Exceptions;
using LaserficheReports.Infrastructure.Configuration;
using LaserficheReports.Infrastructure.Extensions;
using LaserficheReports.Web;
using Npgsql;

var builder = WebApplication.CreateBuilder(args);

// Configuration layering (last source wins): shipped defaults, legacy local
// settings, installer settings, runtime-discovered/admin settings, developer
// local settings, then environment variables. ApiVersionDetectionService writes
// DetectedApiVersion to the runtime file, so this file must also be loaded with
// reloadOnChange for the detected v2 API to take effect without another install.
builder.Configuration.AddJsonFile(
    ReportsConfigPaths.GetLegacyRuntimeConfigPath(builder.Environment.ContentRootPath),
    optional: true,
    reloadOnChange: true);

builder.Configuration.AddJsonFile(
    ReportsConfigPaths.InstallerConfigPath,
    optional: true,
    reloadOnChange: true);

builder.Configuration.AddJsonFile(
    ReportsConfigPaths.RuntimeConfigPath,
    optional: true,
    reloadOnChange: true);

var localSettingsPath = Path.Combine(
    builder.Environment.ContentRootPath,
    "appsettings.Local.json");

builder.Configuration.AddJsonFile(
    localSettingsPath,
    optional: true,
    reloadOnChange: true);

// Environment variables are the final override. This also gives local Windows
// development a reliable fallback when an editor or launch profile changes the
// process working directory. Example: Laserfiche__ServerUrl=https://localhost.
builder.Configuration.AddEnvironmentVariables();

builder.Logging.AddSimpleConsole(options => options.IncludeScopes = true);
try
{
    builder.Logging.AddProvider(new FileLoggerProvider(builder.Configuration["Logging:File:Directory"] is { Length: > 0 } logDirectory
        ? logDirectory
        : Path.Combine(Environment.GetFolderPath(Environment.SpecialFolder.CommonApplicationData), "LaserficheReports", "logs")));
    builder.Logging.AddFilter<FileLoggerProvider>("Microsoft", LogLevel.Warning);
    builder.Logging.AddFilter<FileLoggerProvider>("System", LogLevel.Warning);
}
catch (Exception error) when (error is IOException or UnauthorizedAccessException)
{
    Console.Error.WriteLine("File logging is unavailable: " + error.Message);
}
builder.Services.AddDataProtection();
builder.Services.AddHttpContextAccessor();
builder.Services.AddDistributedMemoryCache();
builder.Services.AddSession(options =>
{
    options.Cookie.HttpOnly = true;
    options.Cookie.IsEssential = true;
    options.Cookie.Name = ".LaserficheReports.Session";
    options.IdleTimeout = TimeSpan.FromHours(8);
});
builder.Services.AddLaserficheInfrastructure(builder.Configuration);
builder.Services.AddHealthChecks().AddCheck<LaserficheReports.Web.Permissions.PermissionBridgeHealthCheck>("permission-bridge-deployment");
builder.Services.AddSingleton<LaserficheReports.Web.Permissions.PermissionVerificationGate>();
builder.Services.AddScoped<LaserficheReports.Web.Permissions.IAuthenticatedLaserfichePrincipalResolver,
    LaserficheReports.Web.Permissions.AuthenticatedLaserfichePrincipalResolver>();
builder.Services.AddScoped<LaserficheReports.Web.Permissions.ILaserficheSdkBridge,
    LaserficheReports.Web.Permissions.ProcessLaserficheSdkBridge>();
builder.Services.AddScoped<LaserficheReports.Web.Permissions.ILaserfichePermissionVerifier,
    LaserficheReports.Web.Permissions.PermissionVerificationService>();
builder.Services.AddScoped<ReportsChatService>();
builder.Services.AddScoped<LaserficheReports.Web.Permissions.IFullHierarchyAuthorizationService,
    LaserficheReports.Web.Permissions.FullHierarchyAuthorizationService>();
builder.Services.AddScoped<LaserficheReports.Web.Permissions.ProtectedReadTracker>();
builder.Services.AddScoped<LaserficheReports.Web.Permissions.PostSearchAuthorizationFilter>();
builder.Services.AddScoped<IContentAuthorizationScope, LaserficheReports.Web.Permissions.ContentAuthorizationScope>();
builder.Services.AddScoped<IFullHierarchyPolicy>(sp =>
    sp.GetRequiredService<LaserficheReports.Web.Permissions.IFullHierarchyAuthorizationService>());
builder.Services.AddTransient<LaserficheReports.Web.Permissions.HierarchyAuthorizationHandler>();
builder.Services.AddHttpClient("LaserficheAuthenticated")
    .AddHttpMessageHandler<LaserficheReports.Web.Permissions.HierarchyAuthorizationHandler>();

builder.Services.AddSingleton<LaserficheReports.Web.Permissions.AuthorizationReceiptCache>();
builder.Services.AddScoped<LaserficheReports.Web.Permissions.ReportAuthorizationReceipts>();
builder.Services.AddScoped<LiveRepositoryReportService>();
builder.Services.AddScoped<AuditTrailSource>();
builder.Services.AddScoped<RecycleBinSource>();
builder.Services.AddSingleton<RecycleBinConfiguration>();
builder.Services.AddScoped<AuditSessionCredentials>();
builder.Services.AddSingleton<AuditTrailConfiguration>();
builder.Services.AddScoped<QuestionRouter>();
builder.Services.AddTransient<GraphCorrelationHandler>();
builder.Services.AddHttpClient("ReportsGraph", client =>
{
    var baseUrl = builder.Configuration["ReportsGraph:BaseUrl"] ?? "http://127.0.0.1:5050";
    var uri = new Uri(baseUrl);
    if (uri.Scheme != Uri.UriSchemeHttp ||
        uri.Host is not ("127.0.0.1" or "localhost" or "::1"))
        throw new InvalidOperationException("ReportsGraph:BaseUrl must be local HTTP.");
    client.BaseAddress = new Uri(uri.AbsoluteUri.TrimEnd('/') + "/");
    var graphTimeout = builder.Configuration.GetValue<int?>("ReportsGraph:TimeoutSeconds") ?? 3600;
    client.Timeout = graphTimeout <= 0 ? Timeout.InfiniteTimeSpan : TimeSpan.FromSeconds(graphTimeout);
}).AddHttpMessageHandler<GraphCorrelationHandler>().ConfigurePrimaryHttpMessageHandler(() => new HttpClientHandler
{
    AllowAutoRedirect = false,
    UseProxy = false
});
// Who may use Reports in a repository: the Admin Portal's "Reports" switch (PortalAccess.cs).
builder.Services.AddOptions<PortalAccessOptions>().Bind(builder.Configuration.GetSection(PortalAccessOptions.Section));
builder.Services.AddHttpClient(PortalAccessClient.HttpClientName).ConfigurePrimaryHttpMessageHandler(() => new HttpClientHandler
{
    AllowAutoRedirect = false,
    UseCookies = false,
    UseProxy = false
});
builder.Services.AddSingleton<IPortalAccessClient, PortalAccessClient>();
// Saved chats per account on the server (ChatHistory.cs).
builder.Services.AddOptions<ChatHistoryOptions>().Bind(builder.Configuration.GetSection(ChatHistoryOptions.Section));
builder.Services.AddSingleton<ChatHistoryStore>();

var app = builder.Build();
var startedAtUtc = DateTimeOffset.UtcNow;

// One boundary maps failures without leaking technical text to the browser.
app.Use(async (context, next) =>
{
    var watch = System.Diagnostics.Stopwatch.StartNew();
    using var scope = app.Logger.BeginScope(new Dictionary<string, object> { ["RequestId"] = context.TraceIdentifier });
    var original = context.RequestAborted;
    using var budget = CancellationTokenSource.CreateLinkedTokenSource(original);
    var path = context.Request.Path;
    var requestTimeout = ReportTimeouts.IsReportRequest(path) ? builder.Configuration.GetValue<int?>("Reports:RequestTimeoutSeconds") ?? 3600 :
        path.StartsWithSegments("/api/ingestion") ? 1800 : path.Value?.EndsWith("/status") == true ? 10 : 60;
    if (requestTimeout > 0) budget.CancelAfter(TimeSpan.FromSeconds(requestTimeout));
    context.RequestAborted = budget.Token;
    try { await next(); }
    catch (Exception ex) when (!context.Response.HasStarted)
    {
        app.Logger.LogWarning(ex, "Request failed Path={Path} DurationMs={DurationMs}", path, watch.ElapsedMilliseconds);
        if (original.IsCancellationRequested) return;
        var timeout = ex is OperationCanceledException or TimeoutException;
        context.Response.StatusCode = timeout ? 504 : ex is ArgumentException ? 400 : 503;
        await context.Response.WriteAsJsonAsync(new { error = timeout ? "request_timeout" : "service_unavailable",
            message = timeout ? "تعذر إكمال الطلب خلال الوقت المحدد، ولم تُعرض نتائج غير مؤكدة. أعد إرسال السؤال." :
                ex is ArgumentException ? "تعذر تنفيذ الطلب. تحقق من المعلومات المدخلة." : "الخدمة المطلوبة غير متاحة حاليًا. أعد المحاولة لاحقًا." }, original);
    }
    finally
    {
        context.RequestAborted = original;
        app.Logger.LogInformation("Stage=TOTAL Path={Path} Status={Status} DurationMs={DurationMs}", path,
            context.Response.StatusCode, watch.ElapsedMilliseconds);
    }
});

app.Logger.LogInformation(
    "Local configuration: File={LocalSettingsPath}; Exists={LocalSettingsExists}; " +
    "LaserficheServerConfigured={ServerConfigured}; RepositoryId={RepositoryId}",
    localSettingsPath,
    File.Exists(localSettingsPath),
    !string.IsNullOrWhiteSpace(builder.Configuration["Laserfiche:ServerUrl"]),
    builder.Configuration["Laserfiche:RepositoryId"] ?? "(missing)");
var portalAccess = app.Services.GetRequiredService<Microsoft.Extensions.Options.IOptions<PortalAccessOptions>>().Value;
if (portalAccess.IsEnabled)
    app.Logger.LogInformation("Admin Portal access: BaseUrl={BaseUrl}; KeySet={KeySet}; CacheSeconds={CacheSeconds}",
        portalAccess.BaseUrl, !string.IsNullOrWhiteSpace(portalAccess.Key), portalAccess.CacheSeconds);
else
    app.Logger.LogInformation("Admin Portal access: not used (PortalAccess:BaseUrl is empty).");

// This single-machine prototype uses the configured Laserfiche credential.
// Never serve its document index to a remote browser.
app.Use(async (context, next) =>
{
    if (!LocalAccess.IsLocalMachine(context.Connection.RemoteIpAddress))
    {
        context.Response.StatusCode = StatusCodes.Status403Forbidden;
        return;
    }
    if (HttpMethods.IsPost(context.Request.Method) &&
        context.Request.Headers.TryGetValue("Origin", out var origin))
    {
        if (!LocalAccess.IsTrustedOrigin(origin.ToString(), context.Request.Scheme,
                context.Request.Host.Port, Environment.MachineName))
        {
            context.Response.StatusCode = StatusCodes.Status403Forbidden;
            return;
        }
    }
    await next();
});
app.UseSession();
// Serialize only session mutations. Reads use the loaded session snapshot and never block navigation during AI generation.
var sessionGates = Enumerable.Range(0, 64).Select(_ => new SemaphoreSlim(1, 1)).ToArray();
app.Use(async (context, next) =>
{
    if (!context.Request.Path.StartsWithSegments("/api")) { await next(); return; }
    var cookie = context.Request.Cookies[".LaserficheReports.Session"] ?? "new-session";
    var gate = sessionGates[(StringComparer.Ordinal.GetHashCode(cookie) & int.MaxValue) % sessionGates.Length];
    var acquired = false;
    var mutatesSession = context.Request.Path.StartsWithSegments("/api/session") ||
        context.Request.Path.Equals(new PathString("/api/audit-trail/credentials"));
    if (!await gate.WaitAsync(TimeSpan.FromSeconds(5), context.RequestAborted))
    {
        context.Response.StatusCode = 409;
        await context.Response.WriteAsJsonAsync(new { error = "session_busy", message = "الجلسة مشغولة حاليًا. أعد المحاولة بعد قليل." });
        return;
    }
    acquired = true;
    try
    {
        await context.Session.LoadAsync(context.RequestAborted);
        var expected = context.Request.Headers["X-Reports-Repository"].ToString();
        if (string.IsNullOrEmpty(expected)) expected = context.Request.Query["repositoryId"].ToString();
        var generation = context.Request.Headers["X-Reports-Session"].ToString();
        if (string.IsNullOrEmpty(generation)) generation = context.Request.Query["sessionGeneration"].ToString();
        var repository = await context.RequestServices.GetRequiredService<IRepositoryContext>()
            .GetActiveRepositoryAsync(context.RequestAborted);
        if (!context.Request.Path.StartsWithSegments("/api/session") &&
            ((!string.IsNullOrEmpty(expected) && !string.Equals(expected, repository.RepositoryId, StringComparison.OrdinalIgnoreCase)) ||
             (!string.IsNullOrEmpty(generation) && generation != context.Session.GetString("ReportsGeneration"))))
        {
            context.Response.StatusCode = 409;
            await context.Response.WriteAsJsonAsync(new { error = "session_scope_changed", message = "تغيّر المستودع في جلسة أخرى. أعد تسجيل الدخول إلى المستودع المطلوب." });
            return;
        }
        // Never permit a report or document read to fall through to the
        // machine's disk/service credentials. Validate the completed interactive
        // session before an endpoint can reach the Repository API.
        var readsRepository = RepositoryReadSession.IsRepositoryReadPath(context.Request.Path);
        if (readsRepository)
        {
            context.Response.Headers.CacheControl = "no-store";
            if (!await RepositoryReadSession.IsAuthorizedAsync(context, repository,
                context.RequestServices.GetRequiredService<ISessionCredentialStore>(), context.RequestAborted))
            {
                context.Response.StatusCode = StatusCodes.Status401Unauthorized;
                await context.Response.WriteAsJsonAsync(new
                {
                    error = "session_identity_unverified",
                    message = "تعذر التحقق من هوية حساب Laserfiche الحالي. سجّل الدخول مرة أخرى."
                });
                return;
            }
        }
        if (!mutatesSession)
        {
            gate.Release();
            acquired = false;
        }
        // The verified account must also hold Reports in this repository (Admin Portal).
        // Asked after the gate is released, so a slow portal never holds up the session.
        if (readsRepository)
        {
            var access = await ReportsPortalGate.DecideAsync(context, repository,
                context.RequestServices.GetRequiredService<ISessionCredentialStore>(), context.RequestAborted);
            if (access != PortalDecision.Allowed)
            {
                await ReportsPortalGate.WriteRefusalAsync(context, access);
                return;
            }
        }
        await next();
    }
    catch (UnauthorizedAccessException) when (!context.Response.HasStarted)
    {
        context.Response.StatusCode = 401;
        await context.Response.WriteAsJsonAsync(new { error = "session_expired", message = "تعذر تجديد جلسة Laserfiche. سجّل الدخول مرة أخرى." });
    }
    catch (LaserficheReports.Web.Permissions.PermissionVerificationException error) when (!context.Response.HasStarted)
    {
        context.Response.StatusCode = error.Decision.HttpStatusCode;
        await context.Response.WriteAsJsonAsync(new { error = "entry_verification", message = error.Message });
    }
    catch (LaserficheException error) when (!context.Response.HasStarted)
    {
        // Fallback is restricted to an observed, failed entry/folder operation. There is
        // intentionally no public privileged verification endpoint or client-supplied identity.
        var routeKey = context.Request.RouteValues.ContainsKey("entryId") ? "entryId" : "folderId";
        if (error.StatusCode is 403 or 404 &&
            int.TryParse(context.Request.RouteValues[routeKey]?.ToString(), out var targetId) && targetId > 0)
        {
            var decision = await context.RequestServices.GetRequiredService<LaserficheReports.Web.Permissions.ILaserfichePermissionVerifier>()
                .VerifyAsync(new(Id: targetId, Kind: routeKey == "folderId" ? "folder" : "document", OperationForbidden: error.StatusCode == 403), context.RequestAborted);
            context.Response.StatusCode = decision.HttpStatusCode;
            await context.Response.WriteAsJsonAsync(new { error = "entry_verification", message = decision.Message });
            return;
        }
        // Without this line a failed reference click (502 on 2026-12-06) left no reason in the web log.
        context.RequestServices.GetRequiredService<ILoggerFactory>().CreateLogger("LaserficheRead").LogWarning(error,
            "Laserfiche read failed Path={Path} Status={Status} Code={Code} RequestId={RequestId}",
            context.Request.Path, error.StatusCode, error.LFErrorCode, context.TraceIdentifier);
        context.Response.StatusCode = error.StatusCode is 401 or 403 or 404 ? error.StatusCode : 502;
        await context.Response.WriteAsJsonAsync(new { error = RepositoryReadError.Message(error), upstreamStatus = error.StatusCode, requestId = context.TraceIdentifier });
    }
    catch (RecycleBinException error) when (!context.Response.HasStarted)
    {
        context.Response.StatusCode = 503;
        await context.Response.WriteAsJsonAsync(new { error = "recycle_bin_unavailable", message = error.Message });
    }
    catch (AuditTrailException error) when (!context.Response.HasStarted)
    {
        context.Response.StatusCode = 503;
        await context.Response.WriteAsJsonAsync(new { error = "audit_trail_unavailable", message = error.Message });
    }
    catch (ArgumentException error) when (!context.Response.HasStarted)
    {
        context.Response.StatusCode = 400;
        await context.Response.WriteAsJsonAsync(new { error = error.Message });
    }
    finally
    {
        if (acquired)
        {
            try { await context.Session.CommitAsync(CancellationToken.None); }
            finally { gate.Release(); }
        }
    }
});
app.MapAuditTrailSetup();
app.MapRecycleBin();
app.UseDefaultFiles();
app.UseStaticFiles(new StaticFileOptions
{
    // Revalidate on updates instead of keeping an old installed UI in the browser.
    OnPrepareResponse = context => context.Context.Response.Headers.CacheControl = "no-cache"
});

app.MapGet("/api/app/status", (IConfiguration config) => Results.Ok(new
{
    application = "Laserfiche Reports",
    mode = "local-only",
    ocrEnabled = config.GetValue("Ocr:Enabled", false),
    processId = Environment.ProcessId,
    startedAtUtc,
    build = ReportsBuildInformation.Read(builder.Environment.ContentRootPath)
}));

app.MapReportSessions();
app.MapRepositoryPicker();
app.MapChatHistory();
app.MapReportSso();
app.MapReportLinks();

app.MapGet("/api/graph/status", async (IHttpClientFactory factory, CancellationToken cancellationToken) =>
{
    try
    {
        using var response = await factory.CreateClient("ReportsGraph").GetAsync("health", cancellationToken);
        return response.IsSuccessStatusCode
            ? Results.Ok(new { status = "ready", engine = "LangGraph" })
            : Results.Json(new { status = "unavailable" }, statusCode: 503);
    }
    catch (HttpRequestException)
    {
        return Results.Json(new { status = "unavailable" }, statusCode: 503);
    }
});

app.MapGet("/api/embeddings/status", async (ITextEmbeddingService embeddings,
    IConfiguration configuration, CancellationToken cancellationToken) =>
{
    try
    {
        var prefix = configuration["LocalAI:QueryEmbeddingPrefix"] ?? "search_query: ";
        var result = await embeddings.CreateEmbeddingsAsync([prefix + "health"], cancellationToken);
        return Results.Ok(new { status = "ready", model = configuration["LocalAI:EmbeddingModel"],
            dimensions = result[0].Length });
    }
    catch (OperationCanceledException) when (cancellationToken.IsCancellationRequested) { throw; }
    catch (Exception exception)
    {
        app.Logger.LogWarning(exception, "Local embedding readiness check failed.");
        return Results.Json(new { status = "unavailable", error = "ollama_embedding_unavailable" }, statusCode: 503);
    }
});

// Read-only, authenticated preflight: a "ready" result only establishes that
// installation/binding data is present, NOT that SDK licensing or permissions work.
app.MapGet("/api/reports/authorization/status", async (
    IRepositoryContext repositories, IConfiguration configuration, CancellationToken ct) =>
{
    var repository = await repositories.GetActiveRepositoryAsync(ct);
    var options = configuration.GetSection("PermissionVerification")
        .Get<LaserficheReports.Web.Permissions.PermissionVerificationOptions>() ?? new();
    var executable = LaserficheReports.Web.Permissions.ProcessLaserficheSdkBridge.ExecutablePath;
    var payloadPresent = OperatingSystem.IsWindows() && Environment.Is64BitProcess && File.Exists(executable);
    var status = LaserficheReports.Web.Permissions.FullHierarchyPreflight.Check(repository, options, payloadPresent);
    return Results.Ok(new
    {
        stage = "authorization_preflight",
        status,
        note = status == "ready_for_live_validation"
            ? "تم العثور على الإعدادات وملفات SDK. لا تزال تجربة Laserfiche الفعلية مطلوبة."
            : "إعداد التحقق من الصلاحيات غير مكتمل؛ لن تُعرض نتائج غير مؤكدة."
    });
});

// Read-only diagnostics use the same selected repository and active session as chat.
app.MapGet("/api/reports/planning-catalog", async (LiveRepositoryReportService reports,
    IRepositoryContext repositories, ISessionCredentialStore sessions, CancellationToken cancellationToken) =>
{
    if (await sessions.TryGetSignedInUserAsync(cancellationToken) is null) return Results.Unauthorized();
    var repository = await repositories.GetActiveRepositoryAsync(cancellationToken);
    return Results.Ok(new { repositoryId = repository.RepositoryId, generatedAt = DateTimeOffset.UtcNow,
        catalog = await reports.CatalogAsync(cancellationToken) });
});

app.MapPost("/api/reports/audit", async (QueryPlan plan, LiveRepositoryReportService reports,
    IRepositoryContext repositories, ISessionCredentialStore sessions, CancellationToken ct) =>
{
    if (await sessions.TryGetAsync(ct) is null) return Results.Unauthorized();
    if (plan.Operation != "audit") return Results.BadRequest(new { error = "استخدم عملية audit فقط." });
    plan.ValidateIntent();
    var repository = await repositories.GetActiveRepositoryAsync(ct);
    return Results.Ok(await reports.CreateAsync(repository.RepositoryId, plan, plan.EntryIds ?? [], ct));
});

app.MapPost("/api/reports/availability", async (AvailabilityRequest request, LiveRepositoryReportService reports,
    IRepositoryContext repositories, ISessionCredentialStore sessions, CancellationToken ct) =>
{
    if (await sessions.TryGetAsync(ct) is null) return Results.Unauthorized();
    var repository = await repositories.GetActiveRepositoryAsync(ct);
    var ids = request.EntryIds ?? [];
    return Results.Ok(await reports.CreateAsync(repository.RepositoryId,
        new QueryPlan("availability", EntryIds: ids, ResultType: "details"), ids, ct));
});

app.MapGet("/api/reports/documents", async (int? page, string? search, ReportsChatService chat,
    ISessionCredentialStore sessions, CancellationToken cancellationToken) =>
{
    if (await sessions.TryGetSignedInUserAsync(cancellationToken) is null) return Results.Unauthorized();
    if (page is < 1 or > 1_000_000 || search?.Length > 200)
        return Results.BadRequest(new { error = "Invalid page or search query." });
    return Results.Ok(await chat.ListAsync(page ?? 1, search, cancellationToken));
});

// One complete folder at a time keeps the user-specific Laserfiche session
// attached to every request and lets a client checkpoint a large repository scan.
app.MapGet("/api/reports/repository/folders/{folderId:int}/children", async (
    int folderId, ILaserficheEntryService entries, IRepositoryContext repositories,
    ISessionCredentialStore sessions, CancellationToken cancellationToken) =>
{
    if (await sessions.TryGetSignedInUserAsync(cancellationToken) is null) return Results.Unauthorized();
    if (folderId < 0) return Results.BadRequest(new { error = "Folder ID cannot be negative." });
    var rootId = folderId == 0
        ? await entries.GetRootEntryIdAsync(cancellationToken)
        : folderId;
    var children = await entries.GetAllFolderChildrenAsync(rootId, cancellationToken);
    var repository = await repositories.GetActiveRepositoryAsync(cancellationToken);
    return Results.Ok(new
    {
        repositoryId = repository.RepositoryId,
        folderId = rootId,
        folders = children.Where(entry => entry.EntryType == LFEntryType.Folder)
            .Select(entry => new { id = entry.Id, name = entry.Name }),
        documents = children.Where(entry => entry.EntryType == LFEntryType.Document)
            .Select(entry => new { id = entry.Id, name = entry.Name,
                modified = entry.LastModifiedTime })
    });
});

app.MapPost("/api/reports/revalidate", async (LaserficheReports.Web.Permissions.ReportRevalidationRequest request,
    LaserficheReports.Web.Permissions.ReportAuthorizationReceipts receipts, CancellationToken ct) =>
    await receipts.ValidateAsync(request.AuthorizationReceipt, ct)
        ? Results.Ok(new { authorized = true })
        : Results.Json(new { error = "report_authorization_expired", message = "تعذر التحقق من صلاحية التقرير المحفوظ. أعد تنفيذ السؤال." }, statusCode: 403));

app.MapPost("/api/reports/chat", async (ChatQuestion request, ReportsChatService chat,
    ISessionCredentialStore sessions, LaserficheReports.Web.Permissions.ReportAuthorizationReceipts receipts,
    LaserficheReports.Web.Permissions.PostSearchAuthorizationFilter authorizationFilter, CancellationToken cancellationToken) =>
{
    if (await sessions.TryGetSignedInUserAsync(cancellationToken) is null) return Results.Unauthorized();
    try
    {
        var result = await chat.AskAsync(request.Question, cancellationToken,
            request.History?.Where(turn => turn is null || turn.Role == "user" || turn.Kind == "clarification").ToArray());
        result = authorizationFilter.PrepareReport(result);
        return Results.Ok(result with { AuthorizationReceipt = await receipts.IssueAsync(result, cancellationToken) });
    }
    catch (UnauthorizedAccessException)
    {
        return Results.Json(new { error = "session_expired", message = "تعذر تجديد جلسة Laserfiche. سجّل الدخول مرة أخرى." }, statusCode: 401);
    }
    catch (LaserficheReports.Web.Permissions.PermissionVerificationException verification)
    {
        // Never present an unavailable authorization service as a successful
        // answer. The UI must retain the actual error instead of caching a
        // receipt-less report and later saying the saved report expired.
        app.Logger.LogWarning("Report authorization blocked Status={Status} TraceId={TraceId}",
            verification.Decision.Status, System.Diagnostics.Activity.Current?.TraceId.ToString() ?? "local");
        return Results.Json(new
        {
            error = "report_authorization_" + verification.Decision.Status.ToString().ToLowerInvariant(),
            stage = "authorization",
            message = verification.Decision.Message
        }, statusCode: verification.Decision.HttpStatusCode);
    }
    catch (AuditTrailException exception)
    {
        return Results.Json(new { error = "audit_trail_unavailable", message = exception.Message }, statusCode: 503);
    }
    catch (GraphServiceException exception)
    {
        app.Logger.LogWarning(exception, "AI dependency failed Stage={Stage} Code={Code}", exception.Stage, exception.Code);
        return Results.Json(new { error = exception.Code, stage = exception.Stage, message = exception.Message }, statusCode: 503);
    }
    catch (ArgumentException exception)
    {
        return Results.BadRequest(new { error = exception.Message });
    }
    catch (LaserficheException exception)
    {
        app.Logger.LogWarning(exception, "Laserfiche read failed Status={Status} Code={Code} RequestId={RequestId}", exception.StatusCode, exception.LFErrorCode, System.Diagnostics.Activity.Current?.Id);
        return Results.Json(new { error = exception.StatusCode == 401 ? "session_expired" : "laserfiche_unavailable",
            message = RepositoryReadError.Message(exception), upstreamStatus = exception.StatusCode, diagnosticId = exception.DiagnosticId },
            statusCode: exception.StatusCode == 401 ? StatusCodes.Status401Unauthorized : StatusCodes.Status503ServiceUnavailable);
    }
    catch (PostgresException exception)
    {
        app.Logger.LogError(exception, "Document search failed in PostgreSQL.");
        return Results.Json(new { error = "document_content_unavailable", message = "محتوى الوثيقة غير متاح حاليًا. أعد المحاولة لاحقًا." }, statusCode: StatusCodes.Status503ServiceUnavailable);
    }
    catch (NpgsqlException exception)
    {
        app.Logger.LogError(exception, "Document database unavailable during chat.");
        return Results.Json(new { error = "supabase_database_unavailable",
            message = "محتوى الوثيقة غير متاح حاليًا. أعد المحاولة لاحقًا." },
            statusCode: StatusCodes.Status503ServiceUnavailable);
    }
    catch (OperationCanceledException) when (cancellationToken.IsCancellationRequested) { throw; }
    catch (Exception exception) when (exception is HttpRequestException or OperationCanceledException or TimeoutException)
    {
        app.Logger.LogWarning(exception, "Local dependency unavailable during chat.");
        return Results.Json(new { error = "local_dependency_unavailable",
            message = exception is OperationCanceledException or TimeoutException ? "تعذر إكمال الطلب خلال الوقت المحدد." :
                "تعذر الاتصال بالخدمة المطلوبة. أعد المحاولة لاحقًا." }, statusCode: 503);
    }
    catch (InvalidOperationException exception)
    {
        app.Logger.LogWarning(exception, "Embedding or LangGraph failed during chat.");
        return Results.Json(new { error = "local_ai_unavailable", message = "خدمة الذكاء الاصطناعي غير متاحة حاليًا. أعد المحاولة لاحقًا." },
            statusCode: StatusCodes.Status503ServiceUnavailable);
    }
    catch (Exception exception) when (exception is not OperationCanceledException)
    {
        var diagnosticId = Guid.NewGuid().ToString("N")[..8];
        app.Logger.LogError(exception, "Chat failed. DiagnosticId={DiagnosticId}", diagnosticId);
        return Results.Json(new { error = "chat_failed", message = "تعذرت معالجة السؤال. راجع سجل التطبيق.", diagnosticId },
            statusCode: StatusCodes.Status500InternalServerError);
    }
});

app.MapGet("/api/laserfiche/status", async (
    ILaserficheRepositoryService repositories,
    CancellationToken cancellationToken) =>
{
    var status = await repositories.TestConnectionAsync(cancellationToken);
    return Results.Ok(status);
});

app.MapGet("/api/laserfiche/repository", async (
    ILaserficheRepositoryService repositories,
    CancellationToken cancellationToken) =>
{
    var repository = await repositories.GetRepositoryInfoAsync(cancellationToken);
    return Results.Ok(repository);
});

app.MapGet("/api/laserfiche/documents/{entryId:int}/pages/{pageNumber:int}/image", async (
    int entryId,
    int pageNumber,
    ILaserficheDocumentService documents,
    ISessionCredentialStore sessions,
    HttpContext httpContext,
    CancellationToken cancellationToken) =>
{
    if (await sessions.TryGetSignedInUserAsync(cancellationToken) is null) return Results.Unauthorized();
    if (entryId <= 0 || pageNumber <= 0)
    {
        return Results.BadRequest(new { error = "Entry ID and page number must be positive." });
    }

    var page = await documents
        .GetPageImageAsync(entryId, pageNumber, cancellationToken);

    // The upstream Laserfiche response must stay alive until ASP.NET finishes
    // copying the streamed page to the caller.
    httpContext.Response.RegisterForDispose(page);

    var extension = string.IsNullOrWhiteSpace(page.Extension) ? ".bin" : page.Extension;
    var fileName = string.IsNullOrWhiteSpace(page.FileName)
        ? $"laserfiche-{entryId}-page-{pageNumber}{extension}"
        : page.FileName;

    return Results.Stream(
        page.Content,
        contentType: page.ContentType,
        fileDownloadName: fileName,
        enableRangeProcessing: false);
});

app.MapPost("/api/ingestion/laserfiche/{entryId:int}", async (
    int entryId,
    ILaserficheDocumentIngestionService ingestion,
    ISessionCredentialStore sessions,
    LaserficheReports.Web.Permissions.ILaserfichePermissionVerifier permissions,
    CancellationToken cancellationToken) =>
{
    if (await sessions.TryGetSignedInUserAsync(cancellationToken) is null) return Results.Unauthorized();
    if (entryId <= 0)
    {
        return Results.BadRequest(new { error = "Entry ID must be positive." });
    }

    try
    {
        var result = await ingestion.IngestMetadataAsync(entryId, cancellationToken);
        return Results.Ok(result);
    }
    catch (LocalOcrException exception)
    {
        return Results.Json(new
        {
            error = "local_ocr_unavailable",
            message = exception.Message,
            preservedExistingIndex = true
        }, statusCode: StatusCodes.Status503ServiceUnavailable);
    }
    catch (PostgresException exception) when (
        exception.SqlState == "XX000" &&
        exception.MessageText.Contains("ENOIDENTIFIER", StringComparison.OrdinalIgnoreCase))
    {
        return Results.Json(new
        {
            error = "supabase_tenant_identifier_missing",
            message = "The Supabase pooler username must include its tenant identifier, for example Username=postgres.YOUR_POOLER_TENANT_ID.",
            preservedExistingIndex = true
        }, statusCode: StatusCodes.Status503ServiceUnavailable);
    }
    catch (PostgresException exception)
    {
        return Results.Json(new
        {
            error = "supabase_write_failed",
            message = exception.MessageText,
            sqlState = exception.SqlState,
            preservedExistingIndex = true
        }, statusCode: StatusCodes.Status503ServiceUnavailable);
    }
    catch (NpgsqlException exception)
    {
        return Results.Json(new
        {
            error = "supabase_database_unavailable",
            message = "The local Supabase/PostgreSQL database is unavailable. Check Supabase:PostgresConnectionString and the database service.",
            databaseError = exception.Message,
            preservedExistingIndex = true
        }, statusCode: StatusCodes.Status503ServiceUnavailable);
    }
    catch (LaserficheException exception)
    {
        if (exception.StatusCode is 403 or 404)
        {
            var decision = await permissions.VerifyAsync(new(Id: entryId, Kind: "document", OperationForbidden: exception.StatusCode == 403), cancellationToken);
            return Results.Json(new { error = "entry_verification", message = decision.Message, preservedExistingIndex = true },
                statusCode: decision.HttpStatusCode);
        }
        app.Logger.LogWarning(exception, "Laserfiche ingestion failed for Entry {EntryId}.", entryId);
        var operation = exception.Message.Contains("entry fields", StringComparison.OrdinalIgnoreCase)
            ? "entry_fields"
            : exception.Message.Contains("Document pages", StringComparison.OrdinalIgnoreCase)
                ? "document_pages"
                : exception.Message.Contains("Page text", StringComparison.OrdinalIgnoreCase)
                    ? "page_text"
                    : "entry";
        var operationLabel = operation switch
        {
            "entry_fields" => "حقول الوثيقة",
            "document_pages" => "قائمة صفحات الوثيقة",
            "page_text" => "نص الصفحة",
            _ => "الوثيقة"
        };
        var status = exception.StatusCode switch
        {
            401 or 429 or >= 500 => StatusCodes.Status503ServiceUnavailable,
            403 => StatusCodes.Status403Forbidden,
            404 => StatusCodes.Status404NotFound,
            _ => StatusCodes.Status422UnprocessableEntity
        };
        return Results.Json(new { error = "laserfiche_entry_failed",
            message = $"تعذرت قراءة {operationLabel} {entryId} من Laserfiche (HTTP {exception.StatusCode}).",
            operation, upstreamStatus = exception.StatusCode, preservedExistingIndex = true }, statusCode: status);
    }
    catch (Exception exception) when (exception is HttpRequestException or TaskCanceledException or InvalidOperationException)
    {
        app.Logger.LogWarning(exception, "Local dependency failed during ingestion of Entry {EntryId}.", entryId);
        return Results.Json(new { error = "ingestion_dependency_unavailable", message = exception.Message,
            preservedExistingIndex = true }, statusCode: StatusCodes.Status503ServiceUnavailable);
    }
    catch (Exception exception) when (exception is not OperationCanceledException)
    {
        var diagnosticId = Guid.NewGuid().ToString("N")[..8];
        app.Logger.LogError(exception, "Ingestion failed for Entry {EntryId}. DiagnosticId={DiagnosticId}", entryId, diagnosticId);
        return Results.Json(new { error = "ingestion_failed", message = "تعذرت فهرسة الوثيقة. راجع سجل التطبيق.",
            diagnosticId, preservedExistingIndex = true }, statusCode: StatusCodes.Status500InternalServerError);
    }
});

app.MapGet("/api/ocr/status", async (
    IHttpClientFactory httpClientFactory,
    CancellationToken cancellationToken) =>
{
    try
    {
        var client = httpClientFactory.CreateClient("PaddleOcr");
        using var response = await client.GetAsync("health", cancellationToken);
        var body = await response.Content.ReadAsStringAsync(cancellationToken);

        if (!response.IsSuccessStatusCode)
        {
            return Results.Json(new
            {
                isReady = false,
                statusCode = (int)response.StatusCode,
                error = "PaddleOCR worker returned an unsuccessful health response."
            }, statusCode: StatusCodes.Status503ServiceUnavailable);
        }

        return Results.Content(body, "application/json; charset=utf-8", statusCode: StatusCodes.Status200OK);
    }
    catch (Exception exception) when (exception is HttpRequestException or TaskCanceledException)
    {
        return Results.Json(new
        {
            isReady = false,
            error = "PaddleOCR worker is unavailable. Start tools/paddleocr-vl/start.ps1."
        }, statusCode: StatusCodes.Status503ServiceUnavailable);
    }
});

app.MapGet("/api/database/status", async (
    IConfiguration configuration,
    CancellationToken cancellationToken) =>
{
    var connectionString = configuration["Supabase:PostgresConnectionString"];
    if (string.IsNullOrWhiteSpace(connectionString))
    {
        return Results.Json(new
        {
            status = "unavailable",
            error = "supabase_connection_string_missing"
        }, statusCode: StatusCodes.Status503ServiceUnavailable);
    }

    try
    {
        var settings = new NpgsqlConnectionStringBuilder(connectionString);
        await using var connection = new NpgsqlConnection(connectionString);
        await connection.OpenAsync(cancellationToken);
        await using var command = new NpgsqlCommand("SELECT 1;", connection);
        await command.ExecuteScalarAsync(cancellationToken);

        return Results.Ok(new
        {
            status = "ready",
            host = settings.Host,
            port = settings.Port,
            database = settings.Database,
            username = settings.Username
        });
    }
    catch (PostgresException exception)
    {
        var problem = DatabaseDiagnostics.Describe(exception);
        return Results.Json(new { status = "unavailable", error = problem.Error,
            message = problem.Message, sqlState = problem.SqlState },
            statusCode: StatusCodes.Status503ServiceUnavailable);
    }
    catch (Exception exception) when (exception is NpgsqlException or ArgumentException)
    {
        return Results.Json(new
        {
            status = "unavailable",
            error = "supabase_connection_failed",
            message = exception.Message
        }, statusCode: StatusCodes.Status503ServiceUnavailable);
    }
});

app.MapHealthChecks("/health");

app.Run();

internal sealed record ChatQuestion(string Question, ChatTurn[]? History = null);
internal sealed record LoginRequest(string Username, string Password, string? RepositoryId = null);
