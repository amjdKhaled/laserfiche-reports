using System.Text.Json;
using LaserficheReports.Application.DTOs;
using LaserficheReports.Application.Interfaces;
using LaserficheReports.Domain.Common;
using LaserficheReports.Domain.Entities;
using Microsoft.AspNetCore.Http;
using Microsoft.Extensions.DependencyInjection;
using Microsoft.Extensions.Logging.Abstractions;
using Xunit;

namespace LaserficheReports.Web.Tests;

public sealed class RepositoryPickerTests
{
    [Fact]
    public void Entries_PutTheOpenRepositoryFirst_ThenByName_WithoutDuplicates()
    {
        var entries = RepositoryPicker.Entries("demo", [Repo("HR"), Repo("DEMO"), Repo("Archive"), Repo("hr"), Repo(" ")]);
        Assert.Equal(["DEMO", "Archive", "HR"], entries.Select(e => e.Id));
    }

    [Fact]
    public void Entries_KeepTheOpenRepository_WhenLaserficheDidNotList_It()
    {
        Assert.Equal(["DEMO"], RepositoryPicker.Entries("DEMO", []).Select(e => e.Id));
        Assert.Equal(["DEMO", "HR"], RepositoryPicker.Entries("DEMO", [Repo("HR")]).Select(e => e.Id));
    }

    [Fact]
    public async Task List_SignedIn_ReadsLaserfiche()
    {
        var (http, store) = SignedIn();
        var service = new Service { Found = [Repo("HR"), Repo("A")] };
        var body = Json(await RepositoryPicker.ListAsync(http, new Repositories(), store, service, NullLoggerFactory.Instance, default));
        Assert.True(body.GetProperty("complete").GetBoolean());
        Assert.Equal(["A", "HR"], body.GetProperty("repositories").EnumerateArray().Select(r => r.GetProperty("id").GetString()));
    }

    [Fact]
    public async Task List_SignedOutOrFailing_OffersOnlyTheOpenRepository()
    {
        var (http, store) = SignedIn();
        http.Session.Remove("ReportsGeneration");
        var service = new Service { Found = [Repo("HR")] };
        var body = Json(await RepositoryPicker.ListAsync(http, new Repositories(), store, service, NullLoggerFactory.Instance, default));
        Assert.False(body.GetProperty("complete").GetBoolean());
        Assert.Equal(0, service.Calls);
        Assert.Equal(["A"], body.GetProperty("repositories").EnumerateArray().Select(r => r.GetProperty("id").GetString()));

        (http, store) = SignedIn();
        service.Fail = true;
        body = Json(await RepositoryPicker.ListAsync(http, new Repositories(), store, service, NullLoggerFactory.Instance, default));
        Assert.False(body.GetProperty("complete").GetBoolean());
        Assert.Single(body.GetProperty("repositories").EnumerateArray());
    }

    [Theory]
    [InlineData(PortalDecision.Allowed, "allowed")]
    [InlineData(PortalDecision.Denied, "denied")]
    [InlineData(PortalDecision.Unavailable, "unavailable")]
    public async Task Access_IsThePortalAnswerForTheChosenRepository(PortalDecision decision, string expected)
    {
        var (http, store) = SignedIn();
        var portal = new Portal { Decision = decision };
        http.RequestServices = new ServiceCollection().AddSingleton<IPortalAccessClient>(portal).BuildServiceProvider();
        var body = Json(await RepositoryPicker.AccessAsync(" HR ", http, new Repositories(), store, default));
        Assert.Equal(expected, body.GetProperty("access").GetString());
        Assert.Equal(("HR", "amjd"), Assert.Single(portal.Asked));
    }

    [Fact]
    public async Task Access_WithoutThePortalCheck_IsAllowed_AndSignedOutLeavesItToLaserfiche()
    {
        var (http, store) = SignedIn();
        http.RequestServices = new ServiceCollection().BuildServiceProvider();
        Assert.Equal("allowed", Json(await RepositoryPicker.AccessAsync("HR", http, new Repositories(), store, default))
            .GetProperty("access").GetString());

        var portal = new Portal { Decision = PortalDecision.Denied };
        http.RequestServices = new ServiceCollection().AddSingleton<IPortalAccessClient>(portal).BuildServiceProvider();
        http.Session.Remove("AuthenticationScopeMethod");
        Assert.Equal("signed-out", Json(await RepositoryPicker.AccessAsync("HR", http, new Repositories(), store, default))
            .GetProperty("access").GetString());
        Assert.Empty(portal.Asked);
    }

    [Fact]
    public async Task Access_RefusesAnEmptyName()
    {
        var (http, store) = SignedIn();
        var result = await RepositoryPicker.AccessAsync("  ", http, new Repositories(), store, default);
        Assert.Equal(StatusCodes.Status400BadRequest, Assert.IsAssignableFrom<IStatusCodeHttpResult>(result).StatusCode);
    }

    private static RepositoryInfo Repo(string id) => new() { RepositoryId = id, RepositoryName = id };

    private static JsonElement Json(IResult result) =>
        JsonSerializer.SerializeToElement(Assert.IsAssignableFrom<IValueHttpResult>(result).Value,
            new JsonSerializerOptions(JsonSerializerDefaults.Web));

    private static (DefaultHttpContext, Credentials) SignedIn()
    {
        var http = new DefaultHttpContext { Session = new MemorySession() };
        http.Session.SetString("AuthenticationScopeMethod", "Reports");
        http.Session.SetString("AuthenticationScopeSubject", "identity-1");
        http.Session.SetString("ActiveRepositoryId", "A");
        http.Session.SetString("ReportsGeneration", "generation-1");
        return (http, new Credentials());
    }

    private sealed class Portal : IPortalAccessClient
    {
        public PortalDecision Decision;
        public readonly List<(string, string)> Asked = [];
        public bool IsEnabled => true;
        public Task<PortalDecision> CheckAsync(string repository, string account, CancellationToken ct)
        { Asked.Add((repository, account)); return Task.FromResult(Decision); }
    }

    private sealed class Service : ILaserficheRepositoryService
    {
        public IReadOnlyList<RepositoryInfo> Found = [];
        public bool Fail;
        public int Calls;
        public Task<IReadOnlyList<RepositoryInfo>> ListRepositoriesAsync(CancellationToken ct = default)
        {
            Calls++;
            return Fail ? throw new HttpRequestException("no route") : Task.FromResult(Found);
        }
        public Task<IReadOnlyList<RepositoryInfo>> DiscoverRepositoriesAsync(string serverUrl, string repositoryId,
            string username, string password, CancellationToken ct = default) => throw new NotSupportedException();
        public Task<RepositoryInfo> GetRepositoryInfoAsync(CancellationToken ct = default) => throw new NotSupportedException();
        public Task<ConnectionStatus> TestConnectionAsync(CancellationToken ct = default) => throw new NotSupportedException();
        public Task<ConnectionStatus> TestConnectionWithCredentialsAsync(string serverUrl, string repositoryId,
            string username, string password, CancellationToken ct = default) => throw new NotSupportedException();
    }

    private sealed class Repositories : IRepositoryContext
    {
        public Task<RepositoryDescriptor> GetActiveRepositoryAsync(CancellationToken ct = default) =>
            Task.FromResult(new RepositoryDescriptor("A", "http://server", "A", "A"));
        public async Task<IReadOnlyList<RepositoryDescriptor>> GetAllRepositoriesAsync(CancellationToken ct = default) =>
            [await GetActiveRepositoryAsync(ct)];
    }

    private sealed class Credentials : ISessionCredentialStore
    {
        public Task StoreAsync(string username, string password, CancellationToken ct = default) => Task.CompletedTask;
        public Task<LaserficheCredential?> TryGetAsync(CancellationToken ct = default) =>
            Task.FromResult<LaserficheCredential?>(new("amjd", "fixture"));
        public Task<string?> TryGetSignedInUserAsync(CancellationToken ct = default) => Task.FromResult<string?>("amjd");
        public Task ClearAsync(CancellationToken ct = default) => Task.CompletedTask;
    }

    private sealed class MemorySession : ISession
    {
        private readonly Dictionary<string, byte[]> values = new(StringComparer.Ordinal);
        public bool IsAvailable => true;
        public string Id => "test";
        public IEnumerable<string> Keys => values.Keys;
        public void Clear() => values.Clear();
        public Task CommitAsync(CancellationToken cancellationToken = default) => Task.CompletedTask;
        public Task LoadAsync(CancellationToken cancellationToken = default) => Task.CompletedTask;
        public void Remove(string key) => values.Remove(key);
        public void Set(string key, byte[] value) => values[key] = value;
        public bool TryGetValue(string key, out byte[] value)
        {
            if (values.TryGetValue(key, out var bytes)) { value = bytes; return true; }
            value = Array.Empty<byte>();
            return false;
        }
    }
}
