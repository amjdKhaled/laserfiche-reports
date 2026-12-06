using System.Net;
using System.Net.Http.Json;
using System.Text.Json;
using LaserficheReports.Application.DTOs;
using LaserficheReports.Application.Interfaces;
using LaserficheReports.Domain.Common;
using Microsoft.AspNetCore.Builder;
using Microsoft.AspNetCore.Hosting;
using Microsoft.AspNetCore.Hosting.Server;
using Microsoft.AspNetCore.Hosting.Server.Features;
using Microsoft.AspNetCore.Http;
using Microsoft.Extensions.DependencyInjection;
using Microsoft.Extensions.Logging;
using Microsoft.AspNetCore.Http.HttpResults;
using Microsoft.Extensions.Logging.Abstractions;
using Microsoft.Extensions.Options;
using Xunit;

namespace LaserficheReports.Web.Tests;

public sealed class ChatHistoryTests : IDisposable
{
    private static readonly JsonSerializerOptions Web = new(JsonSerializerDefaults.Web);
    private readonly string root = Path.Combine(Path.GetTempPath(), "reports-chat-tests-" + Guid.NewGuid().ToString("N"));
    private readonly ChatHistoryOptions options = new();
    private readonly Clock clock = new(new DateTimeOffset(2026, 12, 3, 9, 0, 0, TimeSpan.Zero));
    private readonly ChatOwner admin = new("https://desktop-lr7l5jt", "demo", "admin");

    public ChatHistoryTests() => options.Directory = root;

    public void Dispose()
    {
        if (Directory.Exists(root)) Directory.Delete(root, recursive: true);
    }

    [Fact]
    public async Task SameAccount_SigningInAgain_FindsItsChats()
    {
        // The bug of 2026-12-02: every sign-in opened an empty history. The owner is the account, not the sign-in.
        var store = Store();
        var id = Guid.NewGuid();
        await Save(store, admin, id, Chat("اعرض الوثائق التي أنشئت هذا الشهر"));

        var nextSignIn = new ChatOwner("https://DESKTOP-LR7L5JT/", "Demo", " Admin ");
        var chats = await store.ListAsync(nextSignIn, default);
        Assert.Equal(id.ToString("D"), Assert.Single(chats).Id);
        Assert.Equal(new[] { "اعرض الوثائق التي أنشئت هذا الشهر" }, chats[0].Questions);
        Assert.NotNull(await store.GetAsync(nextSignIn, id, default));
    }

    [Fact]
    public async Task AnotherAccount_NeitherSeesNorChangesTheChats()
    {
        var store = Store();
        var id = Guid.NewGuid();
        await Save(store, admin, id, Chat("سؤال المدير"));
        var other = new ChatOwner(admin.Server, admin.Repository, "amir");

        Assert.Empty(await store.ListAsync(other, default));
        Assert.Equal(404, Status(await ChatHistoryEndpoints.GetAsync(store, other, id.ToString(), default)));
        Assert.Equal(404, Status(await ChatHistoryEndpoints.DeleteAsync(store, other, id.ToString(), default)));
        // Saving under the same id makes the other account its own chat; the first account's chat is untouched.
        Assert.Equal(200, Status(await ChatHistoryEndpoints.SaveAsync(store, other, id.ToString(), Body(Chat("سؤال آخر")), default)));
        var adminChat = await store.GetAsync(admin, id, default);
        Assert.Equal("سؤال المدير", adminChat!.Messages[0].GetProperty("text").GetString());
        Assert.Equal(1, Value(await ChatHistoryEndpoints.DeleteAllAsync(store, other, default)).GetProperty("deleted").GetInt32());
        Assert.Single(await store.ListAsync(admin, default));
    }

    [Fact]
    public async Task SameUser_InAnotherRepository_HasSeparateChats()
    {
        var store = Store();
        await Save(store, admin, Guid.NewGuid(), Chat("في demo"));
        Assert.Empty(await store.ListAsync(admin with { Repository = "isb" }, default));
        Assert.Empty(await store.ListAsync(admin with { Server = "https://other-server" }, default));
    }

    [Fact]
    public async Task NamesDoNotShowOnDisk()
    {
        var store = Store();
        await Save(store, admin, Guid.NewGuid(), Chat("سؤال"));
        var folder = Assert.Single(Directory.GetDirectories(root));
        Assert.DoesNotContain("admin", Path.GetFileName(folder), StringComparison.OrdinalIgnoreCase);
        Assert.Equal(64, Path.GetFileName(folder).Length);
    }

    [Fact]
    public async Task SavedAnswers_ComeBackAsSent()
    {
        var store = Store();
        var id = Guid.NewGuid();
        await Save(store, admin, id, Chat("كم عدد الوثائق؟", new { role = "assistant", kind = "answer", text = "**6** وثائق",
            generatedAt = "2026-12-02T23:45:00Z", sources = new[] { new { entryId = 1934, documentName = "ISB - HC - 01" } } }));
        var result = Value(await ChatHistoryEndpoints.GetAsync(store, admin, id.ToString(), default));
        var answer = result.GetProperty("messages")[1];
        Assert.Equal("**6** وثائق", answer.GetProperty("text").GetString());
        Assert.Equal(1934, answer.GetProperty("sources")[0].GetProperty("entryId").GetInt32());
        Assert.Equal("كم عدد الوثائق؟", result.GetProperty("title").GetString());
    }

    [Fact]
    public async Task QuestionsOnly_WhenResultsAreNotStored()
    {
        options.StoreResults = false;
        var store = Store();
        var id = Guid.NewGuid();
        await Save(store, admin, id, Chat("اعرض الوثائق", new { role = "assistant", kind = "answer", text = "ISB - HC - 01",
            generatedAt = "2026-12-02T23:45:00Z", sources = new[] { new { documentName = "ISB - HC - 01" } } }));
        var file = await File.ReadAllTextAsync(Directory.GetFiles(Directory.GetDirectories(root)[0], "*.json").Single(f => !f.EndsWith("index.json")));
        Assert.DoesNotContain("ISB - HC - 01", file);
        var answer = (await store.GetAsync(admin, id, default))!.Messages[1];
        Assert.Equal("withheld", answer.GetProperty("kind").GetString());
        Assert.Equal("2026-12-02T23:45:00Z", answer.GetProperty("generatedAt").GetString());
    }

    [Fact]
    public async Task WaitingQuestion_IsStoredAsStopped()
    {
        var store = Store();
        var id = Guid.NewGuid();
        await Save(store, admin, id, Chat("سؤال", new { role = "assistant", pending = true, text = "جاري البحث..." }));
        var answer = (await store.GetAsync(admin, id, default))!.Messages[1];
        Assert.Equal("error", answer.GetProperty("kind").GetString());
        Assert.False(answer.TryGetProperty("pending", out _));
    }

    [Theory]
    [InlineData("{\"messages\":\"no\"}")]
    [InlineData("{\"title\":\"x\"}")]
    [InlineData("{\"messages\":[{\"role\":\"system\",\"text\":\"x\"}]}")]
    [InlineData("{\"messages\":[\"text\"]}")]
    [InlineData("[]")]
    public async Task BadChats_AreRefused(string body)
    {
        var store = Store();
        Assert.Equal(400, Status(await ChatHistoryEndpoints.SaveAsync(store, admin, Guid.NewGuid().ToString(),
            JsonDocument.Parse(body).RootElement, default)));
        Assert.Empty(await store.ListAsync(admin, default));
    }

    [Fact]
    public async Task ChatId_MustBeAGuid()
    {
        var store = Store();
        Assert.Equal(404, Status(await ChatHistoryEndpoints.SaveAsync(store, admin, "..\\..\\x", Body(Chat("سؤال")), default)));
        Assert.Equal(404, Status(await ChatHistoryEndpoints.GetAsync(store, admin, "../index", default)));
        Assert.False(Directory.Exists(root) && Directory.GetFiles(root, "*", SearchOption.AllDirectories).Length > 0);
    }

    [Fact]
    public async Task TooLargeChat_IsRefused()
    {
        options.MaxChatKilobytes = 1;
        var store = Store();
        Assert.Equal(413, Status(await ChatHistoryEndpoints.SaveAsync(store, admin, Guid.NewGuid().ToString(),
            Body(Chat(new string('س', 2000))), default)));
    }

    [Fact]
    public async Task OldChats_AreDeletedAfterTheRetentionPeriod()
    {
        options.RetentionDays = 90;
        var store = Store();
        var old = Guid.NewGuid();
        await Save(store, admin, old, Chat("قديم"));
        clock.Now = clock.Now.AddDays(91);
        var recent = Guid.NewGuid();
        await Save(store, admin, recent, Chat("جديد"));
        Assert.Equal(recent.ToString("D"), Assert.Single(await store.ListAsync(admin, default)).Id);
        Assert.Null(await store.GetAsync(admin, old, default));
    }

    [Fact]
    public async Task BeyondTheLimit_TheOldestChatGoes()
    {
        options.MaxChatsPerUser = 2;
        var store = Store();
        var ids = new List<Guid>();
        for (var i = 0; i < 3; i++)
        {
            ids.Add(Guid.NewGuid());
            await Save(store, admin, ids[^1], Chat($"سؤال {i}"));
            clock.Now = clock.Now.AddMinutes(1);
        }
        var listed = await store.ListAsync(admin, default);
        Assert.Equal([ids[2].ToString("D"), ids[1].ToString("D")], listed.Select(chat => chat.Id));
    }

    [Fact]
    public async Task SavingAgain_KeepsCreationTime_AndMovesTheChatFirst()
    {
        var store = Store();
        var first = Guid.NewGuid();
        await Save(store, admin, first, Chat("الأول"));
        clock.Now = clock.Now.AddMinutes(5);
        await Save(store, admin, Guid.NewGuid(), Chat("الثاني"));
        clock.Now = clock.Now.AddMinutes(5);
        await Save(store, admin, first, Chat("الأول", new { role = "assistant", text = "إجابة" }, new { role = "user", text = "متابعة" }));
        var listed = await store.ListAsync(admin, default);
        Assert.Equal(first.ToString("D"), listed[0].Id);
        Assert.Equal(new DateTimeOffset(2026, 12, 3, 9, 0, 0, TimeSpan.Zero), listed[0].CreatedAt);
        Assert.Equal(new[] { "الأول", "متابعة" }, listed[0].Questions);
    }

    [Fact]
    public async Task BrokenIndex_IsRebuiltFromTheChats()
    {
        var store = Store();
        var id = Guid.NewGuid();
        await Save(store, admin, id, Chat("سؤال محفوظ"));
        await File.WriteAllTextAsync(Path.Combine(Directory.GetDirectories(root)[0], "index.json"), "{broken");
        var listed = Assert.Single(await store.ListAsync(admin, default));
        Assert.Equal(id.ToString("D"), listed.Id);
        Assert.Equal(new[] { "سؤال محفوظ" }, listed.Questions);
    }

    [Fact]
    public async Task Delete_RemovesTheChat()
    {
        var store = Store();
        var id = Guid.NewGuid();
        await Save(store, admin, id, Chat("سؤال"));
        Assert.Equal(204, Status(await ChatHistoryEndpoints.DeleteAsync(store, admin, id.ToString(), default)));
        Assert.Empty(await store.ListAsync(admin, default));
        Assert.Equal(404, Status(await ChatHistoryEndpoints.DeleteAsync(store, admin, id.ToString(), default)));
    }

    [Fact]
    public async Task Disabled_ListsNothing_AndSavesNothing()
    {
        var store = Store();
        await Save(store, admin, Guid.NewGuid(), Chat("سؤال"));
        options.Enabled = false;
        var list = Value(await ChatHistoryEndpoints.ListAsync(store, admin, default));
        Assert.False(list.GetProperty("enabled").GetBoolean());
        Assert.Equal(0, list.GetProperty("chats").GetArrayLength());
        Assert.Equal(409, Status(await ChatHistoryEndpoints.SaveAsync(store, admin, Guid.NewGuid().ToString(), Body(Chat("x")), default)));
    }

    [Fact]
    public async Task NoSignedInUser_IsRefusedBeforeTheStore()
    {
        var store = Store();
        var called = false;
        var result = await ChatHistoryEndpoints.WithOwner(store, new Repositories(), new Sessions(null), "list",
            _ => { called = true; return Task.FromResult<IResult>(TypedResults.Ok()); }, default);
        Assert.Equal(401, Status(result));
        Assert.False(called);
    }

    [Fact]
    public async Task TheOwner_IsTheSessionsAccountInTheOpenRepository()
    {
        ChatOwner? seen = null;
        await ChatHistoryEndpoints.WithOwner(Store(), new Repositories(), new Sessions("admin"), "list",
            owner => { seen = owner; return Task.FromResult<IResult>(TypedResults.Ok()); }, default);
        Assert.Equal(new ChatOwner("https://desktop-lr7l5jt", "demo", "admin"), seen);
    }

    [Fact]
    public async Task FolderTrouble_IsUnavailable_NotAnExpiredSignIn()
    {
        var result = await ChatHistoryEndpoints.WithOwner(Store(), new Repositories(), new Sessions("admin"), "save",
            _ => throw new UnauthorizedAccessException("Access to the path is denied."), default);
        Assert.Equal(503, Status(result));
        Assert.Equal(ChatHistoryEndpoints.UnavailableError, Value(result).GetProperty("error").GetString());
    }

    [Fact]
    public async Task ParallelSaves_OfOneAccount_KeepEveryChat()
    {
        var store = Store();
        var ids = Enumerable.Range(0, 20).Select(_ => Guid.NewGuid()).ToList();
        await Task.WhenAll(ids.Select(id => Save(store, admin, id, Chat("سؤال"))));
        Assert.Equal(20, (await store.ListAsync(admin, default)).Count);
    }

    [Fact]
    public async Task Routes_SaveListReadAndDelete_OverHttp()
    {
        var builder = WebApplication.CreateBuilder();
        builder.Logging.ClearProviders();
        builder.WebHost.UseUrls("http://127.0.0.1:0");
        builder.Services.AddSingleton<IRepositoryContext, Repositories>();
        builder.Services.AddSingleton<ISessionCredentialStore>(new Sessions("admin"));
        builder.Services.AddSingleton(Store());
        await using var app = builder.Build();
        app.MapChatHistory();
        await app.StartAsync();
        using var client = new HttpClient { BaseAddress = new Uri(app.Services.GetRequiredService<IServer>()
            .Features.Get<IServerAddressesFeature>()!.Addresses.First()) };

        var id = Guid.NewGuid();
        var saved = await client.PostAsJsonAsync($"/api/chats/{id}", Chat("اعرض الوثائق التي أنشئت هذا الشهر"));
        Assert.Equal(HttpStatusCode.OK, saved.StatusCode);
        var list = await client.GetFromJsonAsync<JsonElement>("/api/chats");
        Assert.Equal(id.ToString("D"), list.GetProperty("chats")[0].GetProperty("id").GetString());
        var chat = await client.GetFromJsonAsync<JsonElement>($"/api/chats/{id}");
        Assert.Equal("اعرض الوثائق التي أنشئت هذا الشهر", chat.GetProperty("messages")[0].GetProperty("text").GetString());

        Assert.Equal(HttpStatusCode.NoContent, (await client.PostAsync($"/api/chats/{id}/delete", null)).StatusCode);
        await client.PostAsJsonAsync($"/api/chats/{Guid.NewGuid()}", Chat("ثانية"));
        var all = await client.PostAsync("/api/chats/delete-all", null);
        Assert.Equal(1, (await all.Content.ReadFromJsonAsync<JsonElement>()).GetProperty("deleted").GetInt32());
        Assert.Equal(0, (await client.GetFromJsonAsync<JsonElement>("/api/chats")).GetProperty("chats").GetArrayLength());
        await app.StopAsync();
    }

    private ChatHistoryStore Store() => new(new Monitor(options), NullLogger<ChatHistoryStore>.Instance, clock);

    private async Task Save(ChatHistoryStore store, ChatOwner owner, Guid id, object chat) =>
        Assert.Equal(200, Status(await ChatHistoryEndpoints.SaveAsync(store, owner, id.ToString(), Body(chat), default)));

    private static object Chat(string question, params object[] rest) =>
        new { messages = new object[] { new { role = "user", text = question } }.Concat(rest).ToArray() };

    private static JsonElement Body(object value) => JsonSerializer.SerializeToElement(value, Web);

    private static int? Status(IResult result) => ((IStatusCodeHttpResult)result).StatusCode;

    private static JsonElement Value(IResult result) =>
        JsonSerializer.SerializeToElement(((IValueHttpResult)result).Value, Web);

    private sealed class Clock(DateTimeOffset now) : TimeProvider
    {
        public DateTimeOffset Now { get; set; } = now;
        public override DateTimeOffset GetUtcNow() => Now;
    }

    private sealed class Monitor(ChatHistoryOptions value) : IOptionsMonitor<ChatHistoryOptions>
    {
        public ChatHistoryOptions CurrentValue => value;
        public ChatHistoryOptions Get(string? name) => value;
        public IDisposable? OnChange(Action<ChatHistoryOptions, string?> listener) => null;
    }

    private sealed class Repositories : IRepositoryContext
    {
        public Task<RepositoryDescriptor> GetActiveRepositoryAsync(CancellationToken ct = default) =>
            Task.FromResult(new RepositoryDescriptor("demo", "https://desktop-lr7l5jt", "demo", "demo"));
        public Task<IReadOnlyList<RepositoryDescriptor>> GetAllRepositoriesAsync(CancellationToken ct = default) =>
            Task.FromResult<IReadOnlyList<RepositoryDescriptor>>([]);
    }

    private sealed class Sessions(string? user) : ISessionCredentialStore
    {
        public Task StoreAsync(string username, string password, CancellationToken ct = default) => Task.CompletedTask;
        public Task<LaserficheCredential?> TryGetAsync(CancellationToken ct = default) => Task.FromResult<LaserficheCredential?>(null);
        public Task ClearAsync(CancellationToken ct = default) => Task.CompletedTask;
        public Task<string?> TryGetSignedInUserAsync(CancellationToken ct = default) => Task.FromResult(user);
    }
}
