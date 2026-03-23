import os
import logging
import numpy as np
import soundfile as sf
from typing import Dict, Tuple, Optional, Callable, List
import subprocess
import tempfile
import librosa
from scipy import signal
import threading
import time

logger = logging.getLogger(__name__)

class VocalSeparator:
    """
    Enhanced vocal separator that can separate vocals into different components
    like lead vocals, backing vocals, harmonies, etc.
    """
    
    def __init__(self, progress_callback: Optional[Callable] = None):
        """
        Initialize the vocal separator.
        
        Args:
            progress_callback: Optional callback function for progress updates
        """
        self.progress_callback = progress_callback
        self.sample_rate = 44100
        self.vocal_components = {}
        self.component_volumes = {}
        
    def separate_vocals(self, vocal_file: str, output_dir: str) -> Tuple[bool, Dict[str, str]]:
        """
        Separate a vocal stem into different vocal components.
        
        Args:
            vocal_file: Path to the vocal stem file
            output_dir: Directory to save separated vocal components
            
        Returns:
            Tuple of (success, dict of vocal_type: file_path)
        """
        try:
            self._update_progress("Loading vocal stem...", 10)
            
            if not os.path.exists(vocal_file):
                raise FileNotFoundError(f"Vocal file not found: {vocal_file}")
            
            # Load the vocal audio
            audio, sr = librosa.load(vocal_file, sr=self.sample_rate, mono=False)
            
            if audio.ndim == 1:
                audio = np.array([audio, audio])  # Convert to stereo
            elif audio.ndim > 2:
                audio = audio[:2]  # Take first two channels
            
            self._update_progress("Analyzing vocal characteristics...", 25)
            
            # Create output directory for vocal components
            vocal_output_dir = os.path.join(output_dir, "vocal_components")
            os.makedirs(vocal_output_dir, exist_ok=True)
            
            vocal_stems = {}
            
            # Method 1: Spectral-based separation
            self._update_progress("Performing spectral analysis...", 40)
            spectral_stems = self._spectral_vocal_separation(audio, vocal_output_dir)
            vocal_stems.update(spectral_stems)
            
            # Method 2: Harmonic analysis for lead vs backing
            self._update_progress("Analyzing harmonic content...", 60)
            harmonic_stems = self._harmonic_vocal_separation(audio, vocal_output_dir)
            vocal_stems.update(harmonic_stems)
            
            # Method 3: Temporal analysis for vocal parts
            self._update_progress("Analyzing temporal patterns...", 75)
            temporal_stems = self._temporal_vocal_separation(audio, vocal_output_dir)
            vocal_stems.update(temporal_stems)
            
            # Method 4: Try Spleeter if available
            self._update_progress("Attempting advanced separation...", 85)
            spleeter_stems = self._spleeter_vocal_separation(vocal_file, vocal_output_dir)
            if spleeter_stems:
                vocal_stems.update(spleeter_stems)
            
            # Filter out empty or silent files
            vocal_stems = self._filter_valid_stems(vocal_stems)
            
            self._update_progress("Vocal separation completed", 100)
            
            # Store for mixing later
            self.vocal_components = vocal_stems
            self._initialize_component_volumes()
            
            return True, vocal_stems
            
        except Exception as e:
            self._update_progress(f"Error in vocal separation: {str(e)}", 0)
            return False, {}
    
    def _spectral_vocal_separation(self, audio: np.ndarray, output_dir: str) -> Dict[str, str]:
        """
        Advanced spectral-based vocal separation using multiple techniques.
        """
        vocal_stems = {}
        
        try:
            # Convert to mono for analysis
            if audio.ndim > 1:
                mono_audio = np.mean(audio, axis=0)
            else:
                mono_audio = audio
            
            # Compute STFT with high resolution
            stft = librosa.stft(mono_audio, hop_length=256, n_fft=2048)
            magnitude = np.abs(stft)
            phase = np.angle(stft)
            
            # Frequency analysis
            freqs = librosa.fft_frequencies(sr=self.sample_rate, n_fft=2048)
            
            # Lead vocals: Fundamental frequency tracking
            lead_mask = self._create_lead_vocal_mask(magnitude, freqs)
            
            # Backing vocals: Higher frequency harmonics
            backing_mask = self._create_backing_vocal_mask(magnitude, freqs)
            
            # Harmony: Mid-range harmonics with specific patterns
            harmony_mask = self._create_harmony_mask(magnitude, freqs)
            
            # Whisper/breath: Very high frequencies and noise-like components
            whisper_mask = self._create_whisper_mask(magnitude, freqs)
            
            # Apply masks and reconstruct
            components = {
                'lead_vocal': lead_mask,
                'backing_vocal': backing_mask,
                'harmony': harmony_mask,
                'vocal_whisper': whisper_mask
            }
            
            for component_name, mask in components.items():
                # Apply mask
                masked_stft = magnitude * mask * np.exp(1j * phase)
                
                # Convert back to time domain
                component_audio = librosa.istft(masked_stft, hop_length=256)
                
                # Apply post-processing
                component_audio = self._post_process_vocal_component(
                    component_audio, component_name
                )
                
                # Convert back to stereo if original was stereo
                if audio.ndim > 1:
                    # Simple stereo reconstruction
                    stereo_audio = np.array([component_audio, component_audio])
                    # Add slight stereo separation
                    stereo_audio[1] = np.roll(component_audio, 10)
                else:
                    stereo_audio = component_audio
                
                # Save component
                output_path = os.path.join(output_dir, f"{component_name}.wav")
                sf.write(output_path, stereo_audio.T if stereo_audio.ndim > 1 else stereo_audio, 
                        self.sample_rate)
                
                vocal_stems[component_name] = output_path
                
        except Exception as e:
            print(f"Spectral separation error: {e}")
        
        return vocal_stems
    
    def _create_lead_vocal_mask(self, magnitude: np.ndarray, freqs: np.ndarray) -> np.ndarray:
        """Create mask for lead vocals (fundamental frequencies)."""
        mask = np.zeros_like(magnitude)
        
        # Lead vocals typically 80-1100 Hz with emphasis on 200-800 Hz
        fundamental_range = (freqs >= 80) & (freqs <= 1100)
        emphasis_range = (freqs >= 200) & (freqs <= 800)
        
        # Base mask
        mask[fundamental_range] = 1.0
        mask[emphasis_range] = 2.0
        
        # Apply dynamic range based on spectral content
        spectral_centroid = np.mean(magnitude * freqs[:, np.newaxis], axis=0)
        centroid_mask = (spectral_centroid > 200) & (spectral_centroid < 800)
        
        for i, is_lead_dominant in enumerate(centroid_mask):
            if is_lead_dominant:
                mask[:, i] *= 1.5
        
        return np.clip(mask, 0, 1)
    
    def _create_backing_vocal_mask(self, magnitude: np.ndarray, freqs: np.ndarray) -> np.ndarray:
        """Create mask for backing vocals (higher harmonics)."""
        mask = np.zeros_like(magnitude)
        
        # Backing vocals often in 800-4000 Hz range
        backing_range = (freqs >= 800) & (freqs <= 4000)
        sweet_spot = (freqs >= 1000) & (freqs <= 2500)
        
        mask[backing_range] = 0.8
        mask[sweet_spot] = 1.2
        
        # Reduce where lead vocals are strong
        lead_range = (freqs >= 200) & (freqs <= 800)
        lead_strength = np.mean(magnitude[lead_range], axis=0)
        
        for i, strength in enumerate(lead_strength):
            if strength > np.percentile(lead_strength, 70):
                mask[:, i] *= 0.6
        
        return np.clip(mask, 0, 1)
    
    def _create_harmony_mask(self, magnitude: np.ndarray, freqs: np.ndarray) -> np.ndarray:
        """Create mask for harmonic vocals."""
        mask = np.zeros_like(magnitude)
        
        # Harmonies typically in mid to high range
        harmony_range = (freqs >= 1000) & (freqs <= 6000)
        mask[harmony_range] = 1.0
        
        # Look for harmonic relationships
        for i in range(magnitude.shape[1]):
            spectrum_slice = magnitude[:, i]
            
            # Find peaks
            peaks, _ = signal.find_peaks(spectrum_slice, height=np.max(spectrum_slice) * 0.1)
            
            # Check for harmonic relationships
            if len(peaks) > 1:
                harmonic_score = self._calculate_harmonic_score(freqs[peaks])
                if harmonic_score > 0.5:
                    mask[:, i] *= 1.3
        
        return np.clip(mask, 0, 1)
    
    def _create_whisper_mask(self, magnitude: np.ndarray, freqs: np.ndarray) -> np.ndarray:
        """Create mask for whisper/breath components."""
        mask = np.zeros_like(magnitude)
        
        # Whisper components in high frequencies
        whisper_range = (freqs >= 4000) & (freqs <= 12000)
        mask[whisper_range] = 1.0
        
        # Also include very low energy noise-like components
        noise_threshold = np.percentile(magnitude, 20)
        noise_mask = magnitude < noise_threshold
        mask[noise_mask] = 0.5
        
        return np.clip(mask, 0, 1)
    
    def _harmonic_vocal_separation(self, audio: np.ndarray, output_dir: str) -> Dict[str, str]:
        """Separate vocals based on harmonic content analysis."""
        vocal_stems = {}
        
        try:
            if audio.ndim > 1:
                mono_audio = np.mean(audio, axis=0)
            else:
                mono_audio = audio
            
            # Harmonic-percussive separation
            harmonic, percussive = librosa.effects.hpss(mono_audio, margin=8)
            
            # Further separate harmonic component
            # Lead vocals tend to be more tonal/harmonic
            lead_harmonic = self._filter_frequency_range(harmonic, 80, 1200)
            
            # Backing vocals from remaining harmonic content
            backing_harmonic = harmonic - lead_harmonic
            backing_harmonic = self._filter_frequency_range(backing_harmonic, 400, 4000)
            
            # Save harmonic components
            if np.max(np.abs(lead_harmonic)) > 0.01:
                lead_path = os.path.join(output_dir, "harmonic_lead.wav")
                sf.write(lead_path, lead_harmonic, self.sample_rate)
                vocal_stems['harmonic_lead'] = lead_path
            
            if np.max(np.abs(backing_harmonic)) > 0.01:
                backing_path = os.path.join(output_dir, "harmonic_backing.wav")
                sf.write(backing_path, backing_harmonic, self.sample_rate)
                vocal_stems['harmonic_backing'] = backing_path
            
        except Exception as e:
            print(f"Harmonic separation error: {e}")
        
        return vocal_stems
    
    def _temporal_vocal_separation(self, audio: np.ndarray, output_dir: str) -> Dict[str, str]:
        """Separate vocals based on temporal patterns."""
        vocal_stems = {}
        
        try:
            if audio.ndim > 1:
                mono_audio = np.mean(audio, axis=0)
            else:
                mono_audio = audio
            
            # Onset detection for vocal phrases
            onset_frames = librosa.onset.onset_detect(
                y=mono_audio, sr=self.sample_rate, units='frames'
            )
            onset_times = librosa.frames_to_time(onset_frames, sr=self.sample_rate)
            
            # Segment audio by vocal phrases
            segments = []
            for i in range(len(onset_times) - 1):
                start_sample = int(onset_times[i] * self.sample_rate)
                end_sample = int(onset_times[i + 1] * self.sample_rate)
                segment = mono_audio[start_sample:end_sample]
                segments.append((segment, start_sample, end_sample))
            
            # Classify segments as lead vs backing based on energy and spectral features
            lead_audio = np.zeros_like(mono_audio)
            backing_audio = np.zeros_like(mono_audio)
            
            for segment, start, end in segments:
                if len(segment) < 1024:  # Skip very short segments
                    continue
                
                # Calculate features
                energy = np.mean(segment ** 2)
                spectral_centroid = np.mean(librosa.feature.spectral_centroid(
                    y=segment, sr=self.sample_rate
                ))
                
                # Classify as lead (high energy, mid frequencies) or backing
                if energy > np.percentile([np.mean(s[0] ** 2) for s, _, _ in segments], 60) and \
                   200 < spectral_centroid < 1000:
                    lead_audio[start:end] = segment
                else:
                    backing_audio[start:end] = segment
            
            # Save temporal components
            if np.max(np.abs(lead_audio)) > 0.01:
                temporal_lead_path = os.path.join(output_dir, "temporal_lead.wav")
                sf.write(temporal_lead_path, lead_audio, self.sample_rate)
                vocal_stems['temporal_lead'] = temporal_lead_path
            
            if np.max(np.abs(backing_audio)) > 0.01:
                temporal_backing_path = os.path.join(output_dir, "temporal_backing.wav")
                sf.write(temporal_backing_path, backing_audio, self.sample_rate)
                vocal_stems['temporal_backing'] = temporal_backing_path
                
        except Exception as e:
            print(f"Temporal separation error: {e}")
        
        return vocal_stems
    
    def _spleeter_vocal_separation(self, vocal_file: str, output_dir: str) -> Dict[str, str]:
        """Use Spleeter for advanced vocal separation if available."""
        vocal_stems = {}
        
        try:
            # Check if Spleeter is available
            result = subprocess.run(['spleeter', '--help'], 
                                  capture_output=True, text=True, timeout=10)
            
            if result.returncode != 0:
                return vocal_stems
            
            # Use Spleeter with custom vocal model
            spleeter_output = os.path.join(output_dir, "spleeter_vocals")
            os.makedirs(spleeter_output, exist_ok=True)
            
            cmd = [
                'spleeter', 'separate',
                '-p', 'spleeter:2stems-16kHz',  # Vocals vs accompaniment
                '-o', spleeter_output,
                vocal_file
            ]
            
            result = subprocess.run(cmd, capture_output=True, text=True, timeout=120)
            
            if result.returncode == 0:
                base_name = os.path.splitext(os.path.basename(vocal_file))[0]
                spleeter_dir = os.path.join(spleeter_output, base_name)
                
                if os.path.exists(spleeter_dir):
                    spleeter_vocal_path = os.path.join(spleeter_dir, "vocals.wav")
                    if os.path.exists(spleeter_vocal_path):
                        # Copy the refined vocal
                        refined_path = os.path.join(output_dir, "spleeter_refined.wav")
                        import shutil
                        shutil.copy2(spleeter_vocal_path, refined_path)
                        vocal_stems['spleeter_refined'] = refined_path
            
        except (subprocess.CalledProcessError, subprocess.TimeoutExpired, FileNotFoundError):
            # Spleeter not available or failed, skip
            pass
        except Exception as e:
            print(f"Spleeter error: {e}")
        
        return vocal_stems
    
    def _filter_frequency_range(self, audio: np.ndarray, low_freq: float, high_freq: float) -> np.ndarray:
        """Apply bandpass filter to isolate frequency range."""
        try:
            nyquist = self.sample_rate / 2
            low = max(low_freq / nyquist, 0.01)
            high = min(high_freq / nyquist, 0.99)
            
            if low >= high:
                return np.zeros_like(audio)
            
            b, a = signal.butter(5, [low, high], btype='band')
            return signal.filtfilt(b, a, audio)
        except:
            return audio
    
    def _calculate_harmonic_score(self, frequencies: np.ndarray) -> float:
        """Calculate how harmonic a set of frequencies is."""
        if len(frequencies) < 2:
            return 0.0
        
        # Check for integer ratios between frequencies
        ratios = []
        for i in range(len(frequencies)):
            for j in range(i + 1, len(frequencies)):
                ratio = frequencies[j] / frequencies[i]
                ratios.append(ratio)
        
        # Count how many ratios are close to integers
        harmonic_count = 0
        for ratio in ratios:
            closest_int = round(ratio)
            if abs(ratio - closest_int) < 0.1:
                harmonic_count += 1
        
        return harmonic_count / len(ratios) if ratios else 0.0
    
    def _post_process_vocal_component(self, audio: np.ndarray, component_type: str) -> np.ndarray:
        """Apply component-specific post-processing."""
        try:
            if component_type == 'lead_vocal':
                # Enhance clarity for lead vocals
                audio = self._enhance_vocal_clarity(audio)
            elif component_type == 'backing_vocal':
                # Smooth backing vocals
                audio = self._smooth_audio(audio)
            elif component_type == 'harmony':
                # Enhance harmonics
                audio = self._enhance_harmonics(audio)
            elif component_type == 'vocal_whisper':
                # Enhance high frequency content
                audio = self._enhance_high_frequencies(audio)
            
            return audio
        except:
            return audio
    
    def _enhance_vocal_clarity(self, audio: np.ndarray) -> np.ndarray:
        """Enhance clarity of vocal audio."""
        # Apply slight compression and EQ
        try:
            # Simple dynamic range compression
            threshold = 0.7
            ratio = 3.0
            compressed = np.where(np.abs(audio) > threshold,
                                threshold + (np.abs(audio) - threshold) / ratio,
                                np.abs(audio)) * np.sign(audio)
            
            # Enhance presence frequencies (2-5 kHz)
            enhanced = self._apply_eq_boost(compressed, 2000, 5000, 1.2)
            return enhanced
        except:
            return audio
    
    def _smooth_audio(self, audio: np.ndarray) -> np.ndarray:
        """Apply smoothing to audio."""
        try:
            # Simple moving average smoothing
            window_size = min(64, len(audio) // 100)
            if window_size > 1:
                kernel = np.ones(window_size) / window_size
                return np.convolve(audio, kernel, mode='same')
            return audio
        except:
            return audio
    
    def _enhance_harmonics(self, audio: np.ndarray) -> np.ndarray:
        """Enhance harmonic content."""
        try:
            # Add subtle harmonic distortion
            enhanced = audio + 0.1 * np.tanh(3 * audio)
            return np.clip(enhanced, -1, 1)
        except:
            return audio
    
    def _enhance_high_frequencies(self, audio: np.ndarray) -> np.ndarray:
        """Enhance high frequency content."""
        try:
            # High-pass filter and boost
            nyquist = self.sample_rate / 2
            high_freq = 4000 / nyquist
            if high_freq < 0.99:
                b, a = signal.butter(3, high_freq, btype='high')
                high_passed = signal.filtfilt(b, a, audio)
                return audio + 0.3 * high_passed
            return audio
        except:
            return audio
    
    def _apply_eq_boost(self, audio: np.ndarray, low_freq: float, high_freq: float, gain: float) -> np.ndarray:
        """Apply EQ boost to frequency range."""
        try:
            nyquist = self.sample_rate / 2
            low = max(low_freq / nyquist, 0.01)
            high = min(high_freq / nyquist, 0.99)
            
            if low >= high:
                return audio
            
            # Create bandpass filter
            b, a = signal.butter(3, [low, high], btype='band')
            filtered = signal.filtfilt(b, a, audio)
            
            # Apply gain and mix back
            return audio + (gain - 1.0) * filtered
        except:
            return audio
    
    def _filter_valid_stems(self, vocal_stems: Dict[str, str]) -> Dict[str, str]:
        """Filter out empty or silent vocal stems."""
        valid_stems = {}
        
        for stem_name, file_path in vocal_stems.items():
            try:
                if os.path.exists(file_path):
                    # Check if file has meaningful audio content
                    audio, _ = sf.read(file_path)
                    if audio.ndim > 1:
                        audio = np.mean(audio, axis=1)
                    
                    # Check RMS energy
                    rms = np.sqrt(np.mean(audio ** 2))
                    if rms > 0.001:  # Threshold for meaningful audio
                        valid_stems[stem_name] = file_path
                    else:
                        # Remove silent file
                        try:
                            os.remove(file_path)
                        except:
                            pass
            except:
                continue
        
        return valid_stems
    
    def _initialize_component_volumes(self):
        """Initialize volume controls for vocal components."""
        self.component_volumes = {stem: 1.0 for stem in self.vocal_components.keys()}
    
    def set_component_volume(self, component: str, volume: float):
        """Set volume for a specific vocal component."""
        if component in self.component_volumes:
            self.component_volumes[component] = max(0.0, min(1.0, volume))
    
    def get_available_components(self) -> List[str]:
        """Get list of available vocal components."""
        return list(self.vocal_components.keys())
    
    def mix_vocal_components(self, selected_components: List[str], 
                           custom_volumes: Optional[Dict[str, float]] = None) -> Optional[np.ndarray]:
        """
        Mix selected vocal components with specified volumes.
        
        Args:
            selected_components: List of component names to mix
            custom_volumes: Optional custom volume levels
            
        Returns:
            Mixed audio data or None if failed
        """
        try:
            if not selected_components or not self.vocal_components:
                return None
            
            volumes = custom_volumes or self.component_volumes
            mixed_audio = None
            max_length = 0
            
            # Load all selected components
            loaded_components = {}
            for component in selected_components:
                if component in self.vocal_components:
                    file_path = self.vocal_components[component]
                    if os.path.exists(file_path):
                        audio, _ = sf.read(file_path)
                        if audio.ndim == 1:
                            audio = np.array([audio, audio]).T  # Convert to stereo
                        loaded_components[component] = audio
                        max_length = max(max_length, len(audio))
            
            if not loaded_components:
                return None
            
            # Initialize mixed audio
            mixed_audio = np.zeros((max_length, 2))
            
            # Mix components
            for component, audio in loaded_components.items():
                volume = volumes.get(component, 1.0)
                
                # Pad audio to max length if necessary
                if len(audio) < max_length:
                    padded_audio = np.zeros((max_length, 2))
                    padded_audio[:len(audio)] = audio
                    audio = padded_audio
                
                mixed_audio += audio * volume
            
            # Normalize to prevent clipping
            max_val = np.max(np.abs(mixed_audio))
            if max_val > 1.0:
                mixed_audio = mixed_audio / max_val
            
            return mixed_audio
            
        except Exception as e:
            self._update_progress(f"Mixing error: {str(e)}", 0)
            return None
    
    def export_vocal_mix(self, selected_components: List[str], output_file: str,
                        custom_volumes: Optional[Dict[str, float]] = None) -> bool:
        """
        Export a mix of selected vocal components to a file.
        
        Args:
            selected_components: List of component names to export
            output_file: Output file path
            custom_volumes: Optional custom volume levels
            
        Returns:
            True if successful, False otherwise
        """
        try:
            mixed_audio = self.mix_vocal_components(selected_components, custom_volumes)
            
            if mixed_audio is not None:
                sf.write(output_file, mixed_audio, self.sample_rate)
                return True
            
            return False
            
        except Exception as e:
            self._update_progress(f"Export error: {str(e)}", 0)
            return False
    
    def play_component(self, component: str) -> bool:
        """
        Play a single vocal component.
        
        Args:
            component: Component name to play
            
        Returns:
            True if playback started successfully
        """
        try:
            if component not in self.vocal_components:
                return False
            
            file_path = self.vocal_components[component]
            if not os.path.exists(file_path):
                return False
            
            # Use pygame for simple playback
            try:
                import pygame
                pygame.mixer.init(frequency=self.sample_rate, size=-16, channels=2, buffer=1024)
                pygame.mixer.music.load(file_path)
                pygame.mixer.music.play()
                return True
            except ImportError:
                # Fallback to system player
                import subprocess
                import sys
                
                if sys.platform == "win32":
                    subprocess.Popen(["start", file_path], shell=True)
                elif sys.platform == "darwin":
                    subprocess.Popen(["open", file_path])
                else:
                    subprocess.Popen(["xdg-open", file_path])
                
                return True
                
        except Exception as e:
            print(f"Playback error: {e}")
            return False
    
    def get_component_info(self, component: str) -> Dict:
        """
        Get information about a vocal component.
        
        Args:
            component: Component name
            
        Returns:
            Dictionary with component information
        """
        info = {
            'name': component,
            'exists': False,
            'duration': 0.0,
            'sample_rate': 0,
            'channels': 0,
            'file_size': 0
        }
        
        try:
            if component in self.vocal_components:
                file_path = self.vocal_components[component]
                if os.path.exists(file_path):
                    info['exists'] = True
                    info['file_size'] = os.path.getsize(file_path)
                    
                    # Get audio info
                    audio_info = sf.info(file_path)
                    info['duration'] = audio_info.duration
                    info['sample_rate'] = audio_info.samplerate
                    info['channels'] = audio_info.channels
                    
        except Exception as e:
            print(f"Error getting component info: {e}")
        
        return info
    def _extract_pitch_range(self, audio: np.ndarray, pitches: np.ndarray, 
                        magnitudes: np.ndarray, low_freq: float, high_freq: float) -> np.ndarray:
        """
        Extract audio in specific pitch range with improved quality.
        Uses soft masking and harmonic preservation.
        """
        # Short-time Fourier Transform
        stft = librosa.stft(audio, hop_length=512, n_fft=2048)
        magnitude = np.abs(stft)
        phase = np.angle(stft)
        
        # Get frequency bins
        freqs = librosa.fft_frequencies(sr=self.sample_rate, n_fft=2048)
        
        # Create a soft mask for the primary range
        # Use a Gaussian-like transition at the edges to avoid "blur" and artifacts
        mask = np.zeros_like(magnitude)
        
        # Transition width (Hz)
        transition = 20.0
        
        # Fundamental range mask
        low_bound = low_freq
        high_bound = high_freq
        
        # Calculate soft mask using a sigmoid-like transition
        # Weight = 1.0 inside [low, high], tapers to 0.0 outside
        def get_soft_mask(f_array, low, high, trans):
            m = np.ones_like(f_array)
            # Fade in
            m *= 0.5 * (1 + np.tanh((f_array - low) / (trans / 2)))
            # Fade out
            m *= 0.5 * (1 - np.tanh((f_array - high) / (trans / 2)))
            return m

        primary_mask = get_soft_mask(freqs, low_bound, high_bound, transition)
        
        # Add harmonic preservation (first 3 harmonics)
        # This adds clarity to the voice
        harmonic_mask = np.zeros_like(primary_mask)
        for h in [2, 3]:
            h_low = low_bound * h
            h_high = high_bound * h
            if h_low < self.sample_rate / 2:
                harmonic_mask = np.maximum(harmonic_mask, get_soft_mask(freqs, h_low, h_high, transition * h))
        
        # Combine masks (primary range + harmonics)
        final_mask_1d = np.maximum(primary_mask, harmonic_mask * 0.5)
        
        # Broadcast to STFT shape
        mask = final_mask_1d[:, np.newaxis]
        
        # Apply mask
        masked_stft = magnitude * mask * np.exp(1j * phase)
        
        # Convert back to time domain
        voice_audio = librosa.istft(masked_stft, hop_length=512)
        
        # Normalization - Ensure the sound is "loud" enough
        # Peak normalize if there's any content
        max_val = np.max(np.abs(voice_audio))
        if max_val > 0.0001:
            voice_audio = voice_audio / max_val * 0.9  # Normalize to -0.9 peak
            
        return voice_audio
    def separate_voice_types(self, vocal_file: str, output_dir: str = None) -> Tuple[bool, Dict[str, str]]:
        """
        Separate vocals into voice types (Soprano / Alto / Tenor / Bass) using:
          1. pyin probabilistic pitch estimation — assigns each time-frame to the
             voice type whose fundamental-frequency range it falls in.
          2. Wiener ratio masking — blends temporal frame-scores with a gentle
             spectral preference so reconstruction is artefact-free.

        This is fundamentally different from frequency-band filtering: a tenor
        phrase (F0 ~160 Hz) gets routed to the tenor track regardless of whether
        the harmonics extend into the soprano frequency range.
        """
        try:
            if not output_dir or not os.path.isdir(output_dir):
                output_dir = os.path.dirname(vocal_file)

            logger.info("[VOICE] loading vocal stem for pitch-guided separation")
            self._update_progress("Loading vocal stem…", 5)

            sr = self.sample_rate
            audio, _ = librosa.load(vocal_file, sr=sr, mono=False)
            if audio.ndim == 1:
                audio = np.array([audio, audio])
            elif audio.ndim > 2:
                audio = audio[:2]
            mono = np.mean(audio, axis=0).astype(np.float32)

            # ── STFT ────────────────────────────────────────────────────────
            hop, n_fft = 512, 2048
            stft  = librosa.stft(mono, n_fft=n_fft, hop_length=hop)
            mag   = np.abs(stft).astype(np.float32)      # (n_freq, n_frames)
            phase = np.angle(stft)
            freqs = librosa.fft_frequencies(sr=sr, n_fft=n_fft)
            n_freq, n_frames = mag.shape

            # ── pyin pitch estimation ────────────────────────────────────────
            # Returns per-frame F0 estimate + per-frame voiced probability.
            # fill_na=0.0 replaces NaN unvoiced frames with 0.
            self._update_progress("Estimating pitch (pyin)…", 20)
            logger.info("[VOICE] running pyin pitch tracker")
            f0, _voiced_flag, voiced_probs = librosa.pyin(
                mono,
                fmin=librosa.note_to_hz('B1'),   # ~61 Hz  — lowest bass note
                fmax=librosa.note_to_hz('C7'),   # ~2093 Hz — highest soprano
                sr=sr,
                hop_length=hop,
                fill_na=0.0,
            )
            # Align length (pyin may be off by 1 due to centering)
            if len(f0) > n_frames:
                f0, voiced_probs = f0[:n_frames], voiced_probs[:n_frames]
            elif len(f0) < n_frames:
                pad = n_frames - len(f0)
                f0 = np.concatenate([f0, np.zeros(pad)])
                voiced_probs = np.concatenate([voiced_probs, np.zeros(pad)])

            f0           = f0.astype(np.float32)
            voiced_probs = voiced_probs.astype(np.float32)

            # ── Voice-type definitions ───────────────────────────────────────
            # (f0_lo, f0_hi, spectral_pref_lo, spectral_pref_hi)
            # f0 range  = fundamental-frequency range of that voice class
            # spec_pref = gentle spectral bias toward the natural formant region
            voice_defs = {
                'soprano':    (255, 1047,  400, 5000),
                'alto':       (170,  700,  200, 3500),
                'tenor':      (120,  524,  150, 2500),
                'bass_voice': ( 75,  330,   75, 1500),
            }
            names    = list(voice_defs.keys())
            n_types  = len(names)
            lo_arr   = np.array([v[0] for v in voice_defs.values()], np.float32)
            hi_arr   = np.array([v[1] for v in voice_defs.values()], np.float32)
            mid_arr  = (lo_arr + hi_arr) / 2
            span_arr = (hi_arr - lo_arr)

            # ── Frame-level pitch scores (vectorised) ────────────────────────
            # shape broadcast: (n_types, n_frames)
            f0_b  = f0[None, :]           # (1, n_frames)
            vp_b  = voiced_probs[None, :] # (1, n_frames)
            lo_b  = lo_arr[:, None]
            hi_b  = hi_arr[:, None]
            mid_b = mid_arr[:, None]
            spn_b = span_arr[:, None]

            in_range = (f0_b >= lo_b) & (f0_b <= hi_b)          # bool
            dist     = np.minimum(np.abs(f0_b - lo_b),
                                  np.abs(f0_b - hi_b))           # Hz outside range

            # In-range: score peaks at centre of range, tapers to 0.7 at edges
            score_in  = vp_b * (1.0 - 0.3 * np.abs(f0_b - mid_b) / (spn_b + 1e-6))
            # Out-of-range: decays exponentially with distance
            score_out = vp_b * np.exp(-dist / 60.0) * 0.25
            frame_scores = np.where(in_range, score_in, score_out).astype(np.float32)

            # Suppress unvoiced frames (very low confidence) uniformly
            frame_scores = np.where(vp_b < 0.15, 0.01, frame_scores)

            # Normalise across types so they sum to 1 per frame
            frame_scores /= (frame_scores.sum(axis=0, keepdims=True) + 1e-8)

            # ── Spectral preference weights (gentle, not hard cutoff) ────────
            # shape: (n_types, n_freq)
            plo = np.array([v[2] for v in voice_defs.values()], np.float32)
            phi = np.array([v[3] for v in voice_defs.values()], np.float32)
            freq_w = np.zeros((n_types, n_freq), np.float32)
            for i in range(n_types):
                in_pref = (freqs >= plo[i]) & (freqs <= phi[i])
                freq_w[i, in_pref] = 1.0
                below = freqs < plo[i]
                above = freqs > phi[i]
                freq_w[i, below] = np.clip((freqs[below]) / (plo[i] + 1e-6), 0.1, 1.0)
                freq_w[i, above] = np.clip(1.0 - (freqs[above] - phi[i]) / (phi[i] + 1e-6), 0.1, 1.0)
                freq_w[i] = np.clip(freq_w[i], 0.10, 1.0)

            # ── Wiener-ratio masks ───────────────────────────────────────────
            # raw[i] = freq_w[i,:,None] * frame_scores[i,None,:]  (n_freq, n_frames)
            # Compute denominator first (one pass), then reconstruct one type at a time
            self._update_progress("Building Wiener masks…", 50)
            wiener_denom = np.zeros((n_freq, n_frames), np.float32)
            for i in range(n_types):
                wiener_denom += freq_w[i, :, None] * frame_scores[i, None, :]
            wiener_denom += 1e-8

            # ── Reconstruct each voice type ──────────────────────────────────
            voice_output_dir = os.path.join(output_dir, "voice_types")
            os.makedirs(voice_output_dir, exist_ok=True)
            voice_stems: Dict[str, str] = {}

            for i, name in enumerate(names):
                self._update_progress(f"Reconstructing {name}…", 55 + i * 10)
                raw_i  = freq_w[i, :, None] * frame_scores[i, None, :]  # (n_freq, n_frames)
                mask_i = raw_i / wiener_denom                            # Wiener ratio
                out_stft  = mag * mask_i * np.exp(1j * phase)
                out_audio = librosa.istft(out_stft, hop_length=hop)

                mx = float(np.max(np.abs(out_audio)))
                if mx < 0.004:
                    logger.info(f"[VOICE] {name} below threshold, skipping")
                    continue

                out_audio /= mx
                out_audio *= 0.90
                stereo = np.column_stack([out_audio, out_audio])
                path   = os.path.join(voice_output_dir, f"{name}.wav")
                sf.write(path, stereo, sr)
                voice_stems[name] = path
                logger.info(f"[VOICE] saved {name} → {path}")

            self._update_progress("Voice type separation complete", 100)
            logger.info(f"[VOICE] ✓ types: {list(voice_stems.keys())}")
            return True, voice_stems

        except Exception as e:
            logger.exception(f"[VOICE] separation failed: {e}")
            return False, {}

    def separate_optimized_stems(self, audio_file: str, output_dir: str = None) -> Tuple[bool, Dict[str, str]]:
        """
        Optimized stem separation focused on speed and natural quality.

        Separates audio into:
        1. Lead Vocals - speech-focused, preserves vocal formants
        2. Lead Guitar - melodic guitar lines with attack/sustain preserved
        3. Remaining Instruments - drums, bass, rhythm guitar, keys, synths
        4. Residual / Ambience (optional) - low priority atmospheric content

        Optimizations:
        - Single fast separation pass
        - Minimal denoising for speed
        - Preserves transient detail
        - Avoids metallic/robotic artifacts
        - Allows minor bleed for musicality

        Args:
            audio_file: Path to input audio file
            output_dir: Directory to save separated stems

        Returns:
            Tuple of (success, dict of stem_name: file_path)
        """
        try:
            _t0 = time.perf_counter()
            def _tick(label: str, pct: int = None):
                elapsed = time.perf_counter() - _t0
                logger.info(f"[STEM] {label} | elapsed={elapsed:.2f}s")
                if pct is not None:
                    self._update_progress(label, pct)

            # SAFETY FALLBACK: Use input file directory if output_dir is invalid
            if not output_dir or not os.path.isdir(output_dir):
                output_dir = os.path.dirname(audio_file)
                logger.warning(f"[STEM] output_dir invalid/missing — falling back to {output_dir}")
                self._update_progress(f"Using output path: {output_dir}", 5)

            _tick("Loading audio for optimized separation...", 10)
            logger.info(f"[STEM] input_file={audio_file}  output_dir={output_dir}")

            # Load audio - preserve stereo
            audio, sr = librosa.load(audio_file, sr=self.sample_rate, mono=False)
            logger.info(f"[STEM] audio loaded | shape={audio.shape}  sr={sr}  "
                        f"duration={audio.shape[-1]/sr:.1f}s")

            if audio.ndim == 1:
                audio = np.array([audio, audio])
            elif audio.ndim > 2:
                audio = audio[:2]

            # Work with mono for analysis, preserve stereo for output
            mono_audio = np.mean(audio, axis=0) if audio.ndim > 1 else audio

            _tick("Fast spectral analysis (single pass)...", 25)

            # Single STFT pass - optimized for speed
            hop_length = 512  # Balance between speed and quality
            n_fft = 2048
            stft = librosa.stft(mono_audio, hop_length=hop_length, n_fft=n_fft)
            magnitude = np.abs(stft)
            phase = np.angle(stft)
            freqs = librosa.fft_frequencies(sr=self.sample_rate, n_fft=n_fft)
            logger.info(f"[STEM] STFT done | magnitude.shape={magnitude.shape}  "
                        f"frames={magnitude.shape[1]}")

            _tick("Creating intelligent masks...", 40)

            # LEAD VOCALS MASK
            # Focus: 150Hz-4kHz with emphasis on speech intelligibility
            # Preserve formants, breath, consonants
            # Allow minimal bleed for naturalness
            def create_vocal_mask(mag, freq_array):
                mask = np.zeros_like(mag)

                # Core vocal range with soft edges
                vocal_core = (freq_array >= 150) & (freq_array <= 4000)
                vocal_emphasis = (freq_array >= 300) & (freq_array <= 3000)  # Formant region

                # Base mask with gradient transitions
                mask[vocal_core] = 0.85  # Allow some bleed
                mask[vocal_emphasis] = 1.0  # Full emphasis on speech clarity

                # Soft transitions to avoid artifacts
                transition_low = (freq_array >= 100) & (freq_array < 150)
                transition_high = (freq_array > 4000) & (freq_array <= 5000)
                mask[transition_low] = 0.3
                mask[transition_high] = 0.3

                # Preserve breath/consonants (high freq detail)
                consonant_range = (freq_array >= 4000) & (freq_array <= 8000)
                mask[consonant_range] = 0.4

                return mask

            # LEAD GUITAR MASK
            # Focus: 300Hz-6kHz melodic content
            # Preserve string attack, bends, vibrato, sustain
            # Avoid rhythm guitar/pads
            def create_guitar_mask(mag, freq_array):
                mask = np.zeros_like(mag)

                # Melodic guitar range
                guitar_range = (freq_array >= 300) & (freq_array <= 6000)
                guitar_core = (freq_array >= 500) & (freq_array <= 4000)

                # Detect transients for attack preservation
                # Use spectral flux to identify note attacks
                spectral_diff = np.diff(mag, axis=1, prepend=mag[:, :1])
                transient_energy = np.abs(spectral_diff)
                transient_threshold = np.percentile(transient_energy[guitar_range], 75)

                # Base mask
                mask[guitar_range] = 0.6
                mask[guitar_core] = 0.8

                # Boost transient regions (string attacks) - vectorised
                transient_cols = np.any(transient_energy[guitar_range] > transient_threshold, axis=0)
                mask[guitar_range[:, None] & transient_cols[None, :]] = 1.0

                # Soft transitions
                transition_low = (freq_array >= 200) & (freq_array < 300)
                transition_high = (freq_array > 6000) & (freq_array <= 7000)
                mask[transition_low] = 0.2
                mask[transition_high] = 0.3

                return mask

            logger.info("[STEM] building vocal mask...")
            vocal_mask = create_vocal_mask(magnitude, freqs)
            logger.info("[STEM] vocal mask done")

            logger.info("[STEM] building guitar mask (transient detection)...")
            guitar_mask = create_guitar_mask(magnitude, freqs)
            logger.info("[STEM] guitar mask done")

            _tick("Extracting lead vocals...", 55)

            # Apply masks - preserve phase for natural sound
            logger.info(f"[STEM] applying masks | magnitude={magnitude.shape} vocal_mask={vocal_mask.shape} guitar_mask={guitar_mask.shape}")
            phase_factor = np.exp(1j * phase)
            vocal_stft = magnitude * vocal_mask * phase_factor
            guitar_stft = magnitude * guitar_mask * phase_factor

            # Remaining instruments = original - (vocals + guitar)
            # Use soft subtraction to avoid artifacts
            remaining_stft = magnitude * (1.0 - 0.7 * vocal_mask - 0.6 * guitar_mask) * phase_factor
            logger.info(f"[STEM] masks applied | vocal_stft={vocal_stft.shape} guitar_stft={guitar_stft.shape}")

            _tick("Reconstructing stems (preserving transients)...", 70)

            # ISTFT - convert back to time domain
            logger.info("[STEM] ISTFT vocal...")
            vocal_audio = librosa.istft(vocal_stft, hop_length=hop_length)
            logger.info("[STEM] ISTFT guitar...")
            guitar_audio = librosa.istft(guitar_stft, hop_length=hop_length)
            logger.info("[STEM] ISTFT remaining...")
            remaining_audio = librosa.istft(remaining_stft, hop_length=hop_length)
            logger.info("[STEM] all ISTFTs done")

            # NO heavy denoising - preserve natural timbre
            # Only normalize to prevent clipping
            def normalize_stem(audio_data, target_peak=0.9):
                max_val = np.max(np.abs(audio_data))
                if max_val > 0.001:
                    return audio_data / max_val * target_peak
                return audio_data

            vocal_audio = normalize_stem(vocal_audio, 0.85)
            guitar_audio = normalize_stem(guitar_audio, 0.85)
            remaining_audio = normalize_stem(remaining_audio, 0.90)

            _tick("Saving optimized stems...", 85)

            # Create output directory
            stem_output_dir = os.path.join(output_dir, "optimized_stems")
            os.makedirs(stem_output_dir, exist_ok=True)

            stems = {}

            # Save as stereo with preserved stereo image
            def save_stereo_stem(mono_stem, original_stereo, stem_name):
                # Simple stereo reconstruction preserving original image
                if original_stereo.ndim > 1:
                    # Scale mono stem to match stereo proportions
                    left_ratio = np.mean(np.abs(original_stereo[0])) / (np.mean(np.abs(np.mean(original_stereo, axis=0))) + 1e-10)
                    right_ratio = np.mean(np.abs(original_stereo[1])) / (np.mean(np.abs(np.mean(original_stereo, axis=0))) + 1e-10)

                    stereo_stem = np.array([
                        mono_stem * left_ratio,
                        mono_stem * right_ratio
                    ])
                else:
                    stereo_stem = np.array([mono_stem, mono_stem])

                output_path = os.path.join(stem_output_dir, f"{stem_name}.wav")
                sf.write(output_path, stereo_stem.T, self.sample_rate)
                return output_path

            # Save stems
            logger.info("[STEM] saving stems to disk...")
            stems['lead_vocals'] = save_stereo_stem(vocal_audio, audio, 'lead_vocals')
            logger.info(f"[STEM] saved lead_vocals -> {stems['lead_vocals']}")
            stems['lead_guitar'] = save_stereo_stem(guitar_audio, audio, 'lead_guitar')
            logger.info(f"[STEM] saved lead_guitar -> {stems['lead_guitar']}")
            stems['remaining_instruments'] = save_stereo_stem(remaining_audio, audio, 'remaining_instruments')
            logger.info(f"[STEM] saved remaining_instruments -> {stems['remaining_instruments']}")

            total = time.perf_counter() - _t0
            _tick(f"Optimized separation completed in {total:.1f}s", 100)
            logger.info(f"[STEM] ✓ DONE | total={total:.2f}s | stems={list(stems.keys())}")

            return True, stems

        except Exception as e:
            elapsed = time.perf_counter() - _t0 if '_t0' in dir() else -1
            logger.exception(f"[STEM] ✗ FAILED at {elapsed:.2f}s — {e}")
            self._update_progress(f"Error: {str(e)}", 0)
            import traceback
            traceback.print_exc()
            return False, {}
        

    def cleanup(self):
        """Clean up resources."""
        try:
            import pygame
            if pygame.mixer.get_init():
                pygame.mixer.quit()
        except:
            pass
    
    def _update_progress(self, message: str, percentage: int):
        """Update progress through callback."""
        if self.progress_callback:
            self.progress_callback(message, percentage)