/* Enumerate H.264 profiles. --check-queue also opens one logical device. */
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <strings.h>
#include <vulkan/vulkan.h>

static int has_ext(const VkExtensionProperties *ext, uint32_t n, const char *name)
{
    for (uint32_t i = 0; i < n; ++i)
        if (strcmp(ext[i].extensionName, name) == 0)
            return 1;
    return 0;
}

static void print_profiles(VkPhysicalDevice gpu, PFN_vkGetPhysicalDeviceVideoCapabilitiesKHR query,
                           int encode)
{
    const StdVideoH264ProfileIdc profiles[] = {STD_VIDEO_H264_PROFILE_IDC_BASELINE,
        STD_VIDEO_H264_PROFILE_IDC_MAIN, STD_VIDEO_H264_PROFILE_IDC_HIGH};
    for (size_t i = 0; i < sizeof(profiles) / sizeof(profiles[0]); ++i) {
        VkVideoDecodeH264ProfileInfoKHR dp = {
            .sType = VK_STRUCTURE_TYPE_VIDEO_DECODE_H264_PROFILE_INFO_KHR, .stdProfileIdc = profiles[i],
            .pictureLayout = VK_VIDEO_DECODE_H264_PICTURE_LAYOUT_PROGRESSIVE_KHR};
        VkVideoEncodeH264ProfileInfoKHR ep = {
            .sType = VK_STRUCTURE_TYPE_VIDEO_ENCODE_H264_PROFILE_INFO_KHR, .stdProfileIdc = profiles[i]};
        VkVideoProfileInfoKHR profile = {.sType = VK_STRUCTURE_TYPE_VIDEO_PROFILE_INFO_KHR,
            .pNext = encode ? (const void *)&ep : (const void *)&dp,
            .videoCodecOperation = encode ? VK_VIDEO_CODEC_OPERATION_ENCODE_H264_BIT_KHR
                                         : VK_VIDEO_CODEC_OPERATION_DECODE_H264_BIT_KHR,
            .chromaSubsampling = VK_VIDEO_CHROMA_SUBSAMPLING_420_BIT_KHR,
            .lumaBitDepth = VK_VIDEO_COMPONENT_BIT_DEPTH_8_BIT_KHR,
            .chromaBitDepth = VK_VIDEO_COMPONENT_BIT_DEPTH_8_BIT_KHR};
        VkVideoDecodeH264CapabilitiesKHR dh = {.sType = VK_STRUCTURE_TYPE_VIDEO_DECODE_H264_CAPABILITIES_KHR};
        VkVideoEncodeH264CapabilitiesKHR eh = {.sType = VK_STRUCTURE_TYPE_VIDEO_ENCODE_H264_CAPABILITIES_KHR};
        VkVideoDecodeCapabilitiesKHR dc = {.sType = VK_STRUCTURE_TYPE_VIDEO_DECODE_CAPABILITIES_KHR, .pNext = &dh};
        VkVideoEncodeCapabilitiesKHR ec = {.sType = VK_STRUCTURE_TYPE_VIDEO_ENCODE_CAPABILITIES_KHR, .pNext = &eh};
        VkVideoCapabilitiesKHR caps = {.sType = VK_STRUCTURE_TYPE_VIDEO_CAPABILITIES_KHR,
            .pNext = encode ? (void *)&ec : (void *)&dc};
        VkResult rc = query(gpu, &profile, &caps);
        printf("profile %s idc=%u status=%d", encode ? "encode" : "decode", (unsigned)profiles[i], rc);
        if (rc == VK_SUCCESS)
            printf(" min=%ux%u max=%ux%u dpb_slots=%u", caps.minCodedExtent.width,
                   caps.minCodedExtent.height, caps.maxCodedExtent.width, caps.maxCodedExtent.height,
                   caps.maxDpbSlots);
        putchar('\n');
    }
}

struct queue_test {
    const char *name;
    VkQueueFlags flag;
    VkVideoCodecOperationFlagsKHR operation;
    const char *extensions[3];
};

static const struct queue_test tests[] = {
    {"graphics", VK_QUEUE_GRAPHICS_BIT, 0, {NULL}},
    {"compute", VK_QUEUE_COMPUTE_BIT, 0, {NULL}},
    {"decode", VK_QUEUE_VIDEO_DECODE_BIT_KHR, VK_VIDEO_CODEC_OPERATION_DECODE_H264_BIT_KHR,
        {VK_KHR_VIDEO_QUEUE_EXTENSION_NAME, VK_KHR_VIDEO_DECODE_QUEUE_EXTENSION_NAME, VK_KHR_VIDEO_DECODE_H264_EXTENSION_NAME}},
    {"encode", VK_QUEUE_VIDEO_ENCODE_BIT_KHR, VK_VIDEO_CODEC_OPERATION_ENCODE_H264_BIT_KHR,
        {VK_KHR_VIDEO_QUEUE_EXTENSION_NAME, VK_KHR_VIDEO_ENCODE_QUEUE_EXTENSION_NAME, VK_KHR_VIDEO_ENCODE_H264_EXTENSION_NAME}},
};

static void open_queue(VkPhysicalDevice gpu, uint32_t index, const struct queue_test *test)
{
    const float priority = 1.0f;
    VkDeviceQueueCreateInfo queue_info = {.sType = VK_STRUCTURE_TYPE_DEVICE_QUEUE_CREATE_INFO,
        .queueFamilyIndex = index, .queueCount = 1, .pQueuePriorities = &priority};
    VkDeviceCreateInfo info = {.sType = VK_STRUCTURE_TYPE_DEVICE_CREATE_INFO,
        .queueCreateInfoCount = 1, .pQueueCreateInfos = &queue_info,
        .enabledExtensionCount = test->operation ? 3u : 0u, .ppEnabledExtensionNames = test->extensions};
    VkDevice device;
    VkResult rc = vkCreateDevice(gpu, &info, NULL, &device);
    printf("create_device %s family=%u status=%d", test->name, index, rc);
    if (rc == VK_SUCCESS) {
        VkQueue queue;
        vkGetDeviceQueue(device, index, 0, &queue);
        printf(" queue_returned=%d", queue != VK_NULL_HANDLE);
        vkDestroyDevice(device, NULL);
    }
    putchar('\n');
}

struct selected_queue {
    VkPhysicalDevice device;
    uint32_t family;
};

static int inspect(VkInstance instance, VkPhysicalDevice gpu, const char *target,
                   const struct queue_test *test, struct selected_queue *chosen)
{
    uint32_t n = 0;
    VkResult rc = vkEnumerateDeviceExtensionProperties(gpu, NULL, &n, NULL);
    if (rc != VK_SUCCESS || !n)
        return rc == VK_SUCCESS ? 0 : -1;
    VkExtensionProperties *ext = calloc(n, sizeof(*ext));
    if (!ext)
        return -1;
    rc = vkEnumerateDeviceExtensionProperties(gpu, NULL, &n, ext);
    if (rc != VK_SUCCESS || !has_ext(ext, n, VK_EXT_PCI_BUS_INFO_EXTENSION_NAME)) {
        free(ext);
        return rc == VK_SUCCESS ? 0 : -1;
    }
    VkPhysicalDevicePCIBusInfoPropertiesEXT pci = {.sType = VK_STRUCTURE_TYPE_PHYSICAL_DEVICE_PCI_BUS_INFO_PROPERTIES_EXT};
    VkPhysicalDeviceProperties2 props = {.sType = VK_STRUCTURE_TYPE_PHYSICAL_DEVICE_PROPERTIES_2, .pNext = &pci};
    vkGetPhysicalDeviceProperties2(gpu, &props);
    char bdf[40];
    snprintf(bdf, sizeof(bdf), "%04x:%02x:%02x.%x", pci.pciDomain, pci.pciBus, pci.pciDevice, pci.pciFunction);
    if (props.properties.vendorID != 0x10de || strcasecmp(target, bdf) != 0) {
        free(ext);
        return 0;
    }
    printf("device %s %04x:%04x %s\n", bdf, props.properties.vendorID, props.properties.deviceID, props.properties.deviceName);
    int common = has_ext(ext, n, VK_KHR_VIDEO_QUEUE_EXTENSION_NAME);
    int decode = has_ext(ext, n, VK_KHR_VIDEO_DECODE_QUEUE_EXTENSION_NAME) &&
                 has_ext(ext, n, VK_KHR_VIDEO_DECODE_H264_EXTENSION_NAME);
    int encode = has_ext(ext, n, VK_KHR_VIDEO_ENCODE_QUEUE_EXTENSION_NAME) &&
                 has_ext(ext, n, VK_KHR_VIDEO_ENCODE_H264_EXTENSION_NAME);
    free(ext);
    printf("extensions video=%d decode_h264_with_queue=%d encode_h264_with_queue=%d\n", common, decode, encode);
    uint32_t nq = 0;
    vkGetPhysicalDeviceQueueFamilyProperties2(gpu, &nq, NULL);
    VkQueueFamilyProperties2 *queues = calloc(nq, sizeof(*queues));
    VkQueueFamilyVideoPropertiesKHR *video = calloc(nq, sizeof(*video));
    if (!nq || !queues || !video) {
        free(queues);
        free(video);
        return -1;
    }
    for (uint32_t i = 0; i < nq; ++i) {
        video[i].sType = VK_STRUCTURE_TYPE_QUEUE_FAMILY_VIDEO_PROPERTIES_KHR;
        queues[i].sType = VK_STRUCTURE_TYPE_QUEUE_FAMILY_PROPERTIES_2;
        queues[i].pNext = common ? &video[i] : NULL;
    }
    vkGetPhysicalDeviceQueueFamilyProperties2(gpu, &nq, queues);
    for (uint32_t i = 0; i < nq; ++i) {
        printf("queue %u count=%u flags=%#x video_ops=", i, queues[i].queueFamilyProperties.queueCount,
               queues[i].queueFamilyProperties.queueFlags);
        if (common) printf("%#x\n", video[i].videoCodecOperations);
        else puts("unqueried");
    }
    uint32_t selected = nq;
    if (test) {
        for (uint32_t i = 0; i < nq; ++i) {
            if (queues[i].queueFamilyProperties.queueCount &&
                (queues[i].queueFamilyProperties.queueFlags & test->flag) &&
                (video[i].videoCodecOperations & test->operation) == test->operation) {
                selected = i;
                break;
            }
        }
    }
    free(queues);
    free(video);
    if (test) {
        if (props.properties.apiVersion < VK_API_VERSION_1_3)
            printf("create_device %s skipped=requires_vulkan_1.3\n", test->name);
        else if (selected == nq ||
                 (test->operation == VK_VIDEO_CODEC_OPERATION_DECODE_H264_BIT_KHR && !(common && decode)) ||
                 (test->operation == VK_VIDEO_CODEC_OPERATION_ENCODE_H264_BIT_KHR && !(common && encode)))
            printf("create_device %s skipped=not_advertised\n", test->name);
        else
            *chosen = (struct selected_queue){.device = gpu, .family = selected};
        return 1;
    }
    if (!common)
        return 1;
    PFN_vkGetPhysicalDeviceVideoCapabilitiesKHR query = (PFN_vkGetPhysicalDeviceVideoCapabilitiesKHR)
        vkGetInstanceProcAddr(instance, "vkGetPhysicalDeviceVideoCapabilitiesKHR");
    if (!query) {
        fprintf(stderr, "Missing vkGetPhysicalDeviceVideoCapabilitiesKHR\n");
        return -1;
    }
    if (decode)
        print_profiles(gpu, query, 0);
    if (encode)
        print_profiles(gpu, query, 1);
    return 1;
}

int main(int argc, char **argv)
{
    const struct queue_test *test = NULL;
    if (argc == 4 && strcmp(argv[2], "--check-queue") == 0)
        for (size_t i = 0; i < sizeof(tests) / sizeof(tests[0]); ++i)
            if (strcmp(argv[3], tests[i].name) == 0)
                test = &tests[i];
    if (argc != 2 && !test) {
        fprintf(stderr, "Usage: vk-h264-profiles DDDD:BB:DD.F [--check-queue graphics|compute|decode|encode]\n");
        return 2;
    }
    VkApplicationInfo app = {.sType = VK_STRUCTURE_TYPE_APPLICATION_INFO,
        .apiVersion = test ? VK_API_VERSION_1_3 : VK_API_VERSION_1_1};
    VkInstanceCreateInfo create = {.sType = VK_STRUCTURE_TYPE_INSTANCE_CREATE_INFO, .pApplicationInfo = &app};
    VkInstance instance;
    VkResult rc = vkCreateInstance(&create, NULL, &instance);
    printf("instance status=%d\n", rc);
    if (rc != VK_SUCCESS)
        return 2;
    uint32_t n = 0;
    rc = vkEnumeratePhysicalDevices(instance, &n, NULL);
    VkPhysicalDevice *devices = n ? calloc(n, sizeof(*devices)) : NULL;
    if (rc == VK_SUCCESS && n && devices)
        rc = vkEnumeratePhysicalDevices(instance, &n, devices);
    printf("enumeration status=%d count=%u\n", rc, n);
    int matches = 0;
    struct selected_queue chosen = {0};
    if (rc == VK_SUCCESS && devices) {
        for (uint32_t i = 0; i < n; ++i) {
            int result = inspect(instance, devices[i], argv[1], test, &chosen);
            if (result < 0) {
                matches = -1;
                break;
            }
            matches += result;
        }
    }
    free(devices);
    if (matches == 1 && test && chosen.device)
        open_queue(chosen.device, chosen.family, test);
    vkDestroyInstance(instance, NULL);
    if (matches != 1)
        fprintf(stderr, "Could not verify exactly one NVIDIA device at %s\n", argv[1]);
    return matches == 1 ? 0 : 2;
}
