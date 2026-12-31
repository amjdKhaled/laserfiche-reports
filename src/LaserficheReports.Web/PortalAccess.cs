using System.Net.Http.Json;
using System.Text.Json;
using System.Text.Json.Serialization;
using LaserficheReports.Application.DTOs;
using LaserficheReports.Application.Interfaces;
using Microsoft.Extensions.Caching.Memory;
using Microsoft.Extensions.Options;

namespace LaserficheReports.Web;

/// <summary>
/// Who may open Reports is decided in the Admin Portal, where the admin gives an
/// account the "Reports" switch per repository. Every repository read asks the
/// portal about the signed-in account and the open repository:
///
///     GET {BaseUrl}/api/systems/reports/access?repo=Demo&amp;user=amir
///     X-Portal-Key: {Key}
///     {"allowed": true, "sections": []}
///
/// and is refused unless the answer is allowed. An answer is kept CacheSeconds,
/// so taking Reports away holds within that time. When the portal does not
/// answer, reads are refused as well: the check fails closed, never open.
/// Without PortalAccess:BaseUrl the check is off and Reports works as before.
/// </summary>
public sealed class PortalAccessOptions
{
    public const string Section = "PortalAccess";

    /// <summary>The Admin Portal, https only, e.g. https://desktop-lr7l5jt:8090.</summary>
    public string BaseUrl { get; set; } = "";

    /// <summary>PORTAL_KEY_REPORTS from the portal's .env. Never logged.</summary>
    public string Key { get; set; } = "";

    public int TimeoutSeconds { get; set; } = 5;
    public int CacheSeconds { get; set; } = 30;

    public bool IsEnabled => !string.IsNullOrWhiteSpace(BaseUrl);
}

public enum PortalDecision { Allowed, Denied, Unavailable }

public interface IPortalAccessClient
{
    bool IsEnabled { get; }

    /// <summary>The portal's answer for this account in this repository.</summary>
    Task<PortalDecision> CheckAsync(string repository, string account, CancellationToken ct);
}

internal sealed class PortalAccessClient(IHttpClientFactory factory, IMemoryCache cache,
    IOptionsMonitor<PortalAccessOptions> options, ILogger<PortalAccessClient> logger) : IPortalAccessClient
{
    internal const string HttpClientName = "AdminPortal";
    internal const string KeyHeader = "X-Portal-Key";

    public bool IsEnabled => options.CurrentValue.IsEnabled;

    public async Task<PortalDecision> CheckAsync(string repository, string account, CancellationToken ct)
    {
        var settings = options.CurrentValue;
        var user = PortalAccountName.From(account);
        var repo = repository?.Trim() ?? "";
        if (user.Length == 0 || repo.Length == 0) return PortalDecision.Denied;

        var cacheKey = $"PortalAccess|{repo.ToLowerInvariant()}|{user}";
        if (cache.TryGetValue(cacheKey, out bool held)) return held ? PortalDecision.Allowed : PortalDecision.Denied;

        if (!Uri.TryCreate(settings.BaseUrl.Trim().TrimEnd('/') + "/", UriKind.Absolute, out var baseUri) ||
            baseUri.Scheme != Uri.UriSchemeHttps || string.IsNullOrWhiteSpace(settings.Key))
        {
            logger.LogError("[PortalAccess] PortalAccess:BaseUrl must be an https address and PortalAccess:Key must be set.");
            return PortalDecision.Unavailable;
        }

        var url = new Uri(baseUri, "api/systems/reports/access?repo=" + Uri.EscapeDataString(repo) +
            "&user=" + Uri.EscapeDataString(user));
        try
        {
            using var request = new HttpRequestMessage(HttpMethod.Get, url);
            request.Headers.Add(KeyHeader, settings.Key.Trim());
            using var budget = CancellationTokenSource.CreateLinkedTokenSource(ct);
            budget.CancelAfter(TimeSpan.FromSeconds(Math.Clamp(settings.TimeoutSeconds, 1, 60)));
            using var response = await factory.CreateClient(HttpClientName).SendAsync(request, budget.Token);
            if (!response.IsSuccessStatusCode)
            {
                logger.LogWarning("[PortalAccess] The Admin Portal answered {Status} for repository {Repository}.",
                    (int)response.StatusCode, repo);
                return PortalDecision.Unavailable;
            }
            var answer = await response.Content.ReadFromJsonAsync<Answer>(budget.Token);
            if (answer is null) return PortalDecision.Unavailable;

            if (settings.CacheSeconds > 0)
                cache.Set(cacheKey, answer.Allowed, TimeSpan.FromSeconds(Math.Min(settings.CacheSeconds, 300)));
            if (!answer.Allowed)
                logger.LogInformation("[PortalAccess] {User} does not hold Reports in repository {Repository}.", user, repo);
            return answer.Allowed ? PortalDecision.Allowed : PortalDecision.Denied;
        }
        catch (Exception error) when (!ct.IsCancellationRequested &&
            error is HttpRequestException or OperationCanceledException or JsonException or NotSupportedException)
        {
            logger.LogWarning("[PortalAccess] The Admin Portal did not answer for repository {Repository}: {Reason}",
                repo, error.GetType().Name);
            return PortalDecision.Unavailable;
        }
    }

    private sealed record Answer([property: JsonRequired] bool Allowed);
}

/// <summary>The account name as the portal keeps it: the Laserfiche name without "@LFDS".</summary>
internal static class PortalAccountName
{
    private const string LfdsSuffix = "@LFDS";

    internal static string From(string? signedIn)
    {
        var name = (signedIn ?? "").Trim();
        if (name.EndsWith(LfdsSuffix, StringComparison.OrdinalIgnoreCase))
            name = name[..^LfdsSuffix.Length].TrimEnd();
        return name.Length is > 0 and <= 256 ? name : "";
    }
}

/// <summary>Where the Reports grant is checked: every repository read and the session status.</summary>
internal static class ReportsPortalGate
{
    internal const string DeniedError = "portal_access_denied";
    internal const string UnavailableError = "portal_access_unavailable";
    internal const string DeniedMessage = "لا تملك صلاحية التقارير في هذا المستودع. اطلبها من مسؤول بوابة الإدارة.";
    internal const string UnavailableMessage = "تعذر التحقق من صلاحيتك من بوابة الإدارة. أعد المحاولة بعد قليل.";

    /// <summary>Call only once the session's identity is verified (RepositoryReadSession).</summary>
    internal static async Task<PortalDecision> DecideAsync(HttpContext context, RepositoryDescriptor repository,
        ISessionCredentialStore sessions, CancellationToken ct)
    {
        // Program.cs always registers the client; a host without it (some tests) has no check, like an empty BaseUrl.
        var portal = context.RequestServices?.GetService<IPortalAccessClient>();
        if (portal is null || !portal.IsEnabled) return PortalDecision.Allowed;
        var user = await sessions.TryGetSignedInUserAsync(ct);
        if (string.IsNullOrWhiteSpace(user)) return PortalDecision.Denied;
        return await portal.CheckAsync(repository.RepositoryId, user, ct);
    }

    internal static string? StatusOf(PortalDecision? decision) => decision switch
    {
        PortalDecision.Allowed => "allowed",
        PortalDecision.Denied => "denied",
        PortalDecision.Unavailable => "unavailable",
        _ => null
    };

    internal static Task WriteRefusalAsync(HttpContext context, PortalDecision decision)
    {
        var unavailable = decision == PortalDecision.Unavailable;
        context.Response.StatusCode = unavailable ? StatusCodes.Status503ServiceUnavailable : StatusCodes.Status403Forbidden;
        return context.Response.WriteAsJsonAsync(new
        {
            error = unavailable ? UnavailableError : DeniedError,
            message = unavailable ? UnavailableMessage : DeniedMessage
        });
    }
}
