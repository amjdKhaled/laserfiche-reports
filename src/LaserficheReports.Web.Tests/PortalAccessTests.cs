using System.Net;
using System.Text;
using LaserficheReports.Application.DTOs;
using LaserficheReports.Application.Interfaces;
using LaserficheReports.Domain.Common;
using Microsoft.AspNetCore.Http;
using Microsoft.Extensions.Caching.Memory;
using Microsoft.Extensions.DependencyInjection;
using Microsoft.Extensions.Logging.Abstractions;
using Microsoft.Extensions.Options;
using Xunit;

namespace LaserficheReports.Web.Tests;

public sealed class PortalAccessTests
{
    private const string Key = "test-reports-key-0123456789abcdefgh";

    [Fact]
    public async Task AllowedAnswer_IsAllowed_AndAsksWithTheKeyForThePortalName()
    {
        var portal = new FakePortal("{\"allowed\":true,\"sections\":[]}");
        var client = Client(portal);
        Assert.Equal(PortalDecision.Allowed, await client.CheckAsync("Demo", " amir@LFDS ", default));
        var request = Assert.Single(portal.Requests);
        Assert.Equal("https://portal.test:8090/api/systems/reports/access?repo=Demo&user=amir", request.Url);
        Assert.Equal(Key, request.Key);
    }

    [Fact]
    public async Task NamesAndRepositoriesAreEscaped()
    {
        var portal = new FakePortal("{\"allowed\":true}");
        await Client(portal).CheckAsync("My Repo", "a&b=c", default);
        Assert.Equal("https://portal.test:8090/api/systems/reports/access?repo=My%20Repo&user=a%26b%3Dc",
            Assert.Single(portal.Requests).Url);
    }

    [Fact]
    public async Task Answers_AreKeptForCacheSeconds_PerRepositoryWhateverItsCase()
    {
        var portal = new FakePortal("{\"allowed\":false,\"sections\":[]}");
        var client = Client(portal);
        Assert.Equal(PortalDecision.Denied, await client.CheckAsync("Demo", "amir", default));
        Assert.Equal(PortalDecision.Denied, await client.CheckAsync("demo", "amir", default));
        Assert.Single(portal.Requests);
        portal.Body = "{\"allowed\":true}";
        Assert.Equal(PortalDecision.Allowed, await client.CheckAsync("isb", "amir", default));
        Assert.Equal(2, portal.Requests.Count);
    }

    [Fact]
    public async Task NoCache_AsksEveryTime()
    {
        var portal = new FakePortal("{\"allowed\":true}");
        var client = Client(portal, o => o.CacheSeconds = 0);
        await client.CheckAsync("Demo", "amir", default);
        portal.Body = "{\"allowed\":false}";
        Assert.Equal(PortalDecision.Denied, await client.CheckAsync("Demo", "amir", default));
    }

    [Theory]
    [InlineData(HttpStatusCode.Unauthorized, "{\"detail\":\"key\"}")]
    [InlineData(HttpStatusCode.NotFound, "{}")]
    [InlineData(HttpStatusCode.InternalServerError, "oops")]
    [InlineData(HttpStatusCode.OK, "{\"sections\":[]}")]
    [InlineData(HttpStatusCode.OK, "not json")]
    [InlineData(HttpStatusCode.OK, "{\"allowed\":\"yes\"}")]
    [InlineData(HttpStatusCode.OK, "null")]
    public async Task AnythingButAClearAnswer_IsUnavailable_AndIsNotKept(HttpStatusCode status, string body)
    {
        var portal = new FakePortal(body, status);
        var client = Client(portal);
        Assert.Equal(PortalDecision.Unavailable, await client.CheckAsync("Demo", "amir", default));
        portal.Status = HttpStatusCode.OK;
        portal.Body = "{\"allowed\":true}";
        Assert.Equal(PortalDecision.Allowed, await client.CheckAsync("Demo", "amir", default));
    }

    [Fact]
    public async Task PortalDown_IsUnavailable()
    {
        var portal = new FakePortal("") { Throw = new HttpRequestException("connection refused") };
        Assert.Equal(PortalDecision.Unavailable, await Client(portal).CheckAsync("Demo", "amir", default));
    }

    [Fact]
    public async Task SlowPortal_IsUnavailableAfterTheTimeout()
    {
        var portal = new FakePortal("{\"allowed\":true}") { Delay = TimeSpan.FromSeconds(10) };
        var watch = System.Diagnostics.Stopwatch.StartNew();
        Assert.Equal(PortalDecision.Unavailable, await Client(portal, o => o.TimeoutSeconds = 1).CheckAsync("Demo", "amir", default));
        Assert.True(watch.Elapsed < TimeSpan.FromSeconds(5), watch.Elapsed.ToString());
    }

    [Fact]
    public async Task CallerGoingAway_IsNotTurnedIntoAnAnswer()
    {
        var portal = new FakePortal("{\"allowed\":true}") { Delay = TimeSpan.FromSeconds(10) };
        using var gone = new CancellationTokenSource(TimeSpan.FromMilliseconds(100));
        await Assert.ThrowsAnyAsync<OperationCanceledException>(() => Client(portal).CheckAsync("Demo", "amir", gone.Token));
    }

    [Theory]
    [InlineData("http://portal.test:8090", Key)]
    [InlineData("portal.test:8090", Key)]
    [InlineData("https://portal.test:8090", "")]
    public async Task BadSettings_AreUnavailable_AndNothingIsSent(string baseUrl, string key)
    {
        var portal = new FakePortal("{\"allowed\":true}");
        var client = Client(portal, o => { o.BaseUrl = baseUrl; o.Key = key; });
        Assert.Equal(PortalDecision.Unavailable, await client.CheckAsync("Demo", "amir", default));
        Assert.Empty(portal.Requests);
    }

    [Theory]
    [InlineData("Demo", "")]
    [InlineData("Demo", "  ")]
    [InlineData("Demo", "@LFDS")]
    [InlineData("", "amir")]
    public async Task NoAccountOrRepository_IsDenied_WithoutAsking(string repository, string account)
    {
        var portal = new FakePortal("{\"allowed\":true}");
        Assert.Equal(PortalDecision.Denied, await Client(portal).CheckAsync(repository, account, default));
        Assert.Empty(portal.Requests);
    }

    [Fact]
    public async Task Gate_HasNoCheckWithoutAClientOrWithoutBaseUrl()
    {
        var repository = new RepositoryDescriptor("Demo", "https://lf", "Demo", "Demo");
        var sessions = new Sessions("amir");
        Assert.Equal(PortalDecision.Allowed,
            await ReportsPortalGate.DecideAsync(new DefaultHttpContext(), repository, sessions, default));

        var portal = new FakePortal("{\"allowed\":false}");
        var off = Context(Client(portal, o => o.BaseUrl = ""));
        Assert.Equal(PortalDecision.Allowed, await ReportsPortalGate.DecideAsync(off, repository, sessions, default));
        Assert.Empty(portal.Requests);
    }

    [Fact]
    public async Task Gate_AsksForTheSignedInAccountInTheOpenRepository()
    {
        var repository = new RepositoryDescriptor("Demo", "https://lf", "Demo", "Demo");
        var portal = new FakePortal("{\"allowed\":false}");
        var http = Context(Client(portal));
        Assert.Equal(PortalDecision.Denied, await ReportsPortalGate.DecideAsync(http, repository, new Sessions("amir"), default));
        Assert.EndsWith("?repo=Demo&user=amir", Assert.Single(portal.Requests).Url);

        Assert.Equal(PortalDecision.Denied, await ReportsPortalGate.DecideAsync(http, repository, new Sessions(null), default));
        Assert.Single(portal.Requests);
    }

    [Theory]
    [InlineData(PortalDecision.Denied, 403, "portal_access_denied")]
    [InlineData(PortalDecision.Unavailable, 503, "portal_access_unavailable")]
    public async Task Refusal_SaysWhyInArabic(PortalDecision decision, int status, string error)
    {
        var http = new DefaultHttpContext();
        http.Response.Body = new MemoryStream();
        await ReportsPortalGate.WriteRefusalAsync(http, decision);
        Assert.Equal(status, http.Response.StatusCode);
        http.Response.Body.Position = 0;
        var body = await new StreamReader(http.Response.Body, Encoding.UTF8).ReadToEndAsync();
        Assert.Contains($"\"error\":\"{error}\"", body);
        Assert.Contains("بوابة الإدارة", body);
    }

    [Theory]
    [InlineData(PortalDecision.Allowed, "allowed")]
    [InlineData(PortalDecision.Denied, "denied")]
    [InlineData(PortalDecision.Unavailable, "unavailable")]
    [InlineData(null, null)]
    public void Status_NamesTheDecision(PortalDecision? decision, string? expected) =>
        Assert.Equal(expected, ReportsPortalGate.StatusOf(decision));

    private static PortalAccessClient Client(FakePortal portal, Action<PortalAccessOptions>? change = null)
    {
        var options = new PortalAccessOptions { BaseUrl = "https://portal.test:8090/", Key = Key, TimeoutSeconds = 5, CacheSeconds = 30 };
        change?.Invoke(options);
        return new PortalAccessClient(new Factory(portal), new MemoryCache(new MemoryCacheOptions()),
            new Monitor(options), NullLogger<PortalAccessClient>.Instance);
    }

    private static DefaultHttpContext Context(IPortalAccessClient client) => new()
    {
        RequestServices = new ServiceCollection().AddSingleton(client).BuildServiceProvider()
    };

    private sealed class FakePortal(string body, HttpStatusCode status = HttpStatusCode.OK) : HttpMessageHandler
    {
        public string Body = body;
        public HttpStatusCode Status = status;
        public Exception? Throw;
        public TimeSpan Delay = TimeSpan.Zero;
        public readonly List<(string Url, string? Key)> Requests = [];

        protected override async Task<HttpResponseMessage> SendAsync(HttpRequestMessage request, CancellationToken ct)
        {
            Requests.Add((request.RequestUri!.AbsoluteUri,
                request.Headers.TryGetValues("X-Portal-Key", out var keys) ? keys.Single() : null));
            if (Delay > TimeSpan.Zero) await Task.Delay(Delay, ct);
            if (Throw is not null) throw Throw;
            return new HttpResponseMessage(Status) { Content = new StringContent(Body, Encoding.UTF8, "application/json") };
        }
    }

    private sealed class Factory(HttpMessageHandler handler) : IHttpClientFactory
    {
        public HttpClient CreateClient(string name) => new(handler, disposeHandler: false);
    }

    private sealed class Monitor(PortalAccessOptions value) : IOptionsMonitor<PortalAccessOptions>
    {
        public PortalAccessOptions CurrentValue => value;
        public PortalAccessOptions Get(string? name) => value;
        public IDisposable? OnChange(Action<PortalAccessOptions, string?> listener) => null;
    }

    private sealed class Sessions(string? user) : ISessionCredentialStore
    {
        public Task StoreAsync(string username, string password, CancellationToken ct = default) => Task.CompletedTask;
        public Task<LaserficheCredential?> TryGetAsync(CancellationToken ct = default) => Task.FromResult<LaserficheCredential?>(null);
        public Task<string?> TryGetSignedInUserAsync(CancellationToken ct = default) => Task.FromResult(user);
        public Task ClearAsync(CancellationToken ct = default) => Task.CompletedTask;
    }
}
