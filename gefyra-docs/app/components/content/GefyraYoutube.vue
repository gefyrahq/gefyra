<script setup lang="ts">
interface Props {
  videoId: string
}

const props = defineProps<Props>()
const isLoaded = ref(false)

function stateChange(event: any) {
  isLoaded.value = event.data === 1
}
</script>

<template>
  <div class="my-5 relative flex items-center justify-center">
    <ScriptYouTubePlayer :video-id="props.videoId" @ready="isLoaded = true" @state-change="stateChange">
      <template #awaitingLoad>
        <div class="top-0 left-0 backdrop-blur-xs absolute size-full" />
        <div
          class="absolute top-1/2 left-1/2 -translate-1/2 transform"
        >
          <UAlert v-if="!isLoaded" class="mb-5" size="sm" color="secondary" variant="solid">
            <template #title>
              <span>Click to load this video. By doing so, you consent to data being transferred to YouTube.</span>
            </template>
            <template #description>
              <div class="flex items-center justify-center">
                <Icon name="i-simple-icons-youtube" :size="48" />
              </div>
            </template>
          </UAlert>
        </div>
      </template>
    </ScriptYouTubePlayer>
  </div>
</template>
